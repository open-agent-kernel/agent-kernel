"""Runs the test on the applied stack and prints the answers. Needs the AWS CLI and Terraform; no packages.

It changes only the three services named in SERVICES, in the cluster that Terraform created.
"""

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).parent
SERVICES = ["scalein-busy", "scalein-idle", "deploy"]
TASKS_PER_SERVICE = 2
POLL_SECONDS = 15
START_LIMIT_SECONDS = 300
TEST_LIMIT_SECONDS = 25 * 60


def refusal(answer):
    """The reason ECS gave for not setting protection, or None when it did."""
    if "protection" in answer:
        return None
    detail = answer.get("failure") or answer.get("error") or {}
    return detail.get("Reason") or detail.get("Code") or json.dumps(answer)


def analyse(tasks, logs, scale_in_at, deploy_at):
    """Turn the final task descriptions and the log lines into the answers. Times are epoch seconds."""

    def lines(task_id, event):
        return [line for line in logs.get(task_id, []) if line["event"] == event]

    def held(task):
        """True when the task was still up at the end of its call, and False when it was stopped earlier."""
        ends = lines(task["id"], "call_end")
        return bool(ends) and (task["stopping_at"] is None or task["stopping_at"] >= ends[0]["t"])

    def refusals(group, since):
        found = [(line["t"], refusal(line["answer"])) for task in group for line in lines(task["id"], "protect") if line["t"] >= since]
        return sorted((t, reason) for t, reason in found if reason)

    def accepted(group):
        return [line["t"] for task in group for line in lines(task["id"], "protect") if not refusal(line["answer"])]

    def summary(found, since):
        return {
            "count": len(found),
            "reasons": sorted({reason for _, reason in found}),
            "first_after_seconds": round(found[0][0] - since) if found else None,
        }

    busy = [t for t in tasks if t["service"] == "scalein-busy"]
    idle = [t for t in tasks if t["service"] == "scalein-idle"]
    old = [t for t in tasks if t["service"] == "deploy" and not t["is_next"]]
    new = [t for t in tasks if t["service"] == "deploy" and t["is_next"]]
    new_protected = accepted(new)
    old_refused = refusals(old, deploy_at)
    first_new = min(new_protected) if new_protected else None
    return {
        "protection_accepted_on_fargate": bool(accepted(busy + old)),
        "scale_in_happened (idle tasks stopped)": bool(idle) and all(t["stopping_at"] for t in idle),
        "scale_in_waited_for_calls": bool(busy) and all(held(t) for t in busy),
        "renewals_refused_after_scale_in": summary(refusals(busy, scale_in_at), scale_in_at),
        "deployment_started_new_tasks": bool(new),
        "deployment_waited_for_calls": bool(old) and all(held(t) for t in old),
        "old_renewals_refused_after_deployment": summary(old_refused, deploy_at),
        "old_renewals_refused_before_new_tasks_were_protected": len([1 for t, _ in old_refused if first_new is None or t < first_new]),
        "new_tasks_got_protection": bool(new_protected),
        "new_protection_refused": summary(refusals(new, deploy_at), deploy_at),
    }


class Driver:
    def __init__(self, config):
        self.config = config
        self.arns = {name: set() for name in SERVICES}

    def aws(self, *args):
        command = ["aws", *args, "--region", self.config["region"], "--output", "json", "--no-cli-pager"]
        done = subprocess.run(command, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f"{' '.join(command[:3])} failed: {done.stderr.strip()}")
        return json.loads(done.stdout) if done.stdout.strip() else {}

    def update(self, service, *args):
        self.aws("ecs", "update-service", "--cluster", self.config["cluster"], "--service", service, *args)

    def services(self):
        found = self.aws("ecs", "describe-services", "--cluster", self.config["cluster"], "--services", *SERVICES)
        for name in SERVICES:
            for status in ("RUNNING", "STOPPED"):
                listed = self.aws("ecs", "list-tasks", "--cluster", self.config["cluster"], "--service-name", name, "--desired-status", status)
                self.arns[name].update(listed["taskArns"])
        return {service["serviceName"]: service for service in found["services"]}

    def scale_in(self):
        """Lower both services to 0 through Application Auto Scaling, which is what a real scale-in uses."""
        at = datetime.now(timezone.utc) + timedelta(seconds=60)
        for name in ("scalein-busy", "scalein-idle"):
            self.aws(
                *("application-autoscaling", "put-scheduled-action", "--service-namespace", "ecs"),
                *("--scalable-dimension", "ecs:service:DesiredCount", "--scheduled-action-name", "scale-in"),
                *("--resource-id", f"service/{self.config['cluster']}/{name}"),
                *("--schedule", f"at({at:%Y-%m-%dT%H:%M:%S})"),
                *("--scalable-target-action", "MinCapacity=0,MaxCapacity=0"),
            )
        return at.timestamp()

    def tasks(self):
        result = []
        for name, arns in self.arns.items():
            if not arns:
                continue
            for task in self.aws("ecs", "describe-tasks", "--cluster", self.config["cluster"], "--tasks", *sorted(arns))["tasks"]:
                stopping = task.get("stoppingAt")
                result.append(
                    {
                        "id": task["taskArn"].rsplit("/", 1)[1],
                        "service": name,
                        "is_next": task["taskDefinitionArn"] == self.config["next_task_definition"],
                        "platform_version": task.get("platformVersion"),
                        "stopping_at": datetime.fromisoformat(stopping).timestamp() if stopping else None,
                        "stopped_reason": task.get("stoppedReason"),
                    }
                )
        return result

    def logs(self):
        result = {}
        for event in self.aws("logs", "filter-log-events", "--log-group-name", self.config["log_group"]).get("events", []):
            try:
                line = json.loads(event["message"])
            except ValueError:
                line = {"event": "other", "t": event["timestamp"] / 1000, "text": event["message"]}
            result.setdefault(event["logStreamName"].rsplit("/", 1)[1], []).append(line)
        return result

    def run(self):
        identity = self.aws("sts", "get-caller-identity")
        if identity["Account"] != self.config["account"]:
            sys.exit(f"The AWS CLI uses account {identity['Account']}, but the stack is in {self.config['account']}")
        if any(service["desiredCount"] for service in self.services().values()) or any(self.arns.values()):
            sys.exit("The services already ran. Destroy the stack and apply it again for a clean run.")
        out = HERE / "results" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
        out.parent.mkdir(exist_ok=True)
        try:
            self.exercise(out)
        finally:
            for name in SERVICES:
                try:
                    self.update(name, "--desired-count", "0")
                except Exception as error:
                    print(f"Could not set {name} to 0 tasks: {error}")
            print("Now run `terraform destroy`: the stack is still there.")

    def exercise(self, out):
        print("Starting 6 tasks")
        for name in SERVICES:
            self.update(name, "--desired-count", str(TASKS_PER_SERVICE))
        limit = time.monotonic() + START_LIMIT_SECONDS
        while any(service["runningCount"] < TASKS_PER_SERVICE for service in self.services().values()):
            if time.monotonic() > limit:
                raise RuntimeError("The tasks did not start in time; see the service events in the ECS console")
            time.sleep(POLL_SECONDS)

        time.sleep(30)  # every busy task has asked for protection at least once
        scale_in_at = self.scale_in()
        deploy_at = time.time()
        self.update("deploy", "--task-definition", self.config["next_task_definition"])
        print("Scale-in is due in 60 s, and a new version is deploying")

        timeline = []
        limit = time.monotonic() + TEST_LIMIT_SECONDS
        while time.monotonic() < limit:
            state = self.services()
            row = {
                name: {
                    "desired": service["desiredCount"],
                    "running": service["runningCount"],
                    "deployments": [
                        {"status": d["status"], "running": d["runningCount"], "rollout": d.get("rolloutState")} for d in service["deployments"]
                    ],
                }
                for name, service in state.items()
            }
            timeline.append({"seconds": round(time.time() - deploy_at), **row})
            counts = "  ".join(f"{name} {row[name]['running']}/{row[name]['desired']}" for name in SERVICES)
            print(f"{timeline[-1]['seconds']:>5} s  {counts}  (deployments: {len(row['deploy']['deployments'])})")
            # Wait for the new tasks' own call as well: it starts 240 s after they do and lasts 180 s.
            finished = row["scalein-busy"]["running"] == 0 and row["scalein-idle"]["running"] == 0 and len(row["deploy"]["deployments"]) == 1
            if finished and row["scalein-busy"]["desired"] == 0 and timeline[-1]["seconds"] > 540:
                break
            time.sleep(POLL_SECONDS)
        else:
            print("Time limit reached; the answers below come from what happened so far")

        time.sleep(15)  # let the last log lines arrive
        final = self.services()
        tasks, logs = self.tasks(), self.logs()
        answers = analyse(tasks, logs, scale_in_at, deploy_at)
        events = {name: [f"{e['createdAt']} {e['message']}" for e in service["events"]] for name, service in final.items()}
        record = {"answers": answers, "scale_in_at": scale_in_at, "deploy_at": deploy_at, "tasks": tasks, "timeline": timeline, "events": events, "logs": logs}
        out.write_text(json.dumps(record, indent=2))
        print(json.dumps(answers, indent=2))
        print(f"Full record: {out}")


if __name__ == "__main__":
    output = subprocess.run(["terraform", f"-chdir={HERE}", "output", "-json", "test"], capture_output=True, text=True)
    if output.returncode or not output.stdout.strip():
        sys.exit(f"No applied stack found: {output.stderr.strip()}")
    Driver(json.loads(output.stdout)).run()
