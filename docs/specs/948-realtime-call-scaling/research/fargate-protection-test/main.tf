# Throwaway test stack for DD12 of ../../design.md. Read README.md first. It shares nothing with any other stack.

terraform {
  required_version = ">= 1.9.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.70.0"
    }
  }
}

variable "region" {
  type        = string
  description = "AWS region to run the test in"
}

variable "prefix" {
  type        = string
  description = "Name prefix of every resource"
  default     = "ak-948-protection-test"
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Purpose = var.prefix }
  }
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

# Network: one public subnet, no NAT gateway, nothing can connect in.

resource "aws_vpc" "this" {
  cidr_block           = "10.94.0.0/24"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = var.prefix }
}

resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
}

resource "aws_subnet" "this" {
  vpc_id     = aws_vpc.this.id
  cidr_block = "10.94.0.0/25"
  tags       = { Name = var.prefix }
}

resource "aws_route_table" "this" {
  vpc_id = aws_vpc.this.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.this.id
  }
}

resource "aws_route_table_association" "this" {
  subnet_id      = aws_subnet.this.id
  route_table_id = aws_route_table.this.id
}

resource "aws_security_group" "this" {
  name_prefix = "${var.prefix}-"
  description = "Outbound HTTPS only"
  vpc_id      = aws_vpc.this.id
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# Roles

locals {
  assume_ecs_tasks = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role" "execution" {
  name               = "${var.prefix}-execution"
  assume_role_policy = local.assume_ecs_tasks
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role" "task" {
  name               = "${var.prefix}-task"
  assume_role_policy = local.assume_ecs_tasks
}

resource "aws_iam_role_policy" "task" {
  name = "protect-own-cluster-tasks"
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["ecs:GetTaskProtection", "ecs:UpdateTaskProtection"]
      Resource = "arn:${data.aws_partition.current.partition}:ecs:${var.region}:${data.aws_caller_identity.current.account_id}:task/${var.prefix}/*"
    }]
  })
}

# Cluster, tasks and services

resource "aws_cloudwatch_log_group" "this" {
  name              = "/ecs/${var.prefix}"
  retention_in_days = 1
}

resource "aws_ecs_cluster" "this" {
  name = var.prefix
}

locals {
  # The call outlasts one protection period (5 min), so a refused renewal shows up as a call cut short.
  tasks = {
    busy = { CALL_DELAY_SECONDS = "0", CALL_SECONDS = "720" }
    idle = { CALL_DELAY_SECONDS = "0", CALL_SECONDS = "0" }
    # The new version of the deployment test: idle for 4 min, then it holds a call too.
    next = { CALL_DELAY_SECONDS = "240", CALL_SECONDS = "180" }
  }
  services = {
    scalein-busy = "busy"
    scalein-idle = "idle"
    deploy       = "busy"
  }
}

resource "aws_ecs_task_definition" "this" {
  for_each                 = local.tasks
  family                   = "${var.prefix}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  container_definitions = jsonencode([{
    name        = "task"
    image       = "public.ecr.aws/docker/library/python:3.13-alpine"
    essential   = true
    command     = ["python", "-u", "-c", file("${path.module}/task.py")]
    environment = [for name, value in each.value : { name = name, value = value }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.this.name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = each.key
      }
    }
  }])
}

# Created with no tasks. run_test.py starts them, so nothing runs between apply and the test.
resource "aws_ecs_service" "this" {
  for_each        = local.services
  name            = each.key
  cluster         = aws_ecs_cluster.this.id
  task_definition = aws_ecs_task_definition.this[each.value].arn
  desired_count   = 0
  launch_type     = "FARGATE"
  force_delete    = true

  network_configuration {
    subnets          = [aws_subnet.this.id]
    security_groups  = [aws_security_group.this.id]
    assign_public_ip = true
  }

  lifecycle {
    ignore_changes = [desired_count, task_definition]
  }

  depends_on = [
    aws_route_table_association.this,
    aws_iam_role_policy.task,
    aws_iam_role_policy_attachment.execution,
  ]
}

resource "aws_appautoscaling_target" "this" {
  for_each           = toset(["scalein-busy", "scalein-idle"])
  min_capacity       = 0
  max_capacity       = 2
  resource_id        = "service/${aws_ecs_cluster.this.name}/${aws_ecs_service.this[each.key].name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"

  lifecycle {
    ignore_changes = [min_capacity, max_capacity]
  }
}

output "test" {
  description = "What run_test.py needs"
  value = {
    account              = data.aws_caller_identity.current.account_id
    region               = var.region
    cluster              = aws_ecs_cluster.this.name
    log_group            = aws_cloudwatch_log_group.this.name
    next_task_definition = aws_ecs_task_definition.this["next"].arn
  }
}
