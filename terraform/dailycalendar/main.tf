# DailyCalendar version 1a (work2): the API Lambda (reached only through CloudFront behind the website sign-in), the inbox (a meeting
# found in a note is added), the briefer (every 5 minutes: an iPhone briefing 10 minutes before each event), the morning digest, settings
# and a small table (Undo records, briefing markers, inbox IDs). Google Calendar is the record. The Google connection is shared with
# DailyDocuments (its encrypted settings). Design: Docs/007-requirements.html and Docs/008-data-model.html.
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 5.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.4" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
  }
  backend "s3" {}
}
provider "aws" {
  region  = "us-east-1"
  profile = var.aws_profile
  default_tags {
    tags = {
      "costaware:system" = "dailycalendar"
      "managed-by"       = "terraform"
      "repo"             = "DailyCalendar"
    }
  }
}
data "aws_caller_identity" "me" {}
data "aws_cloudwatch_event_bus" "suite" { name = var.suite_bus_name }
data "aws_dynamodb_table" "notes" { name = var.notes_table }
data "aws_dynamodb_table" "docs" { name = var.docs_table }
locals {
  account = data.aws_caller_identity.me.account_id
  ssm     = "arn:aws:ssm:us-east-1:${local.account}:parameter"
  lambdas = {
    api     = { handler = "dailycalendar.handlers.api_handler", timeout = 30, memory = 512 }
    inbox   = { handler = "dailycalendar.handlers.inbox_handler", timeout = 60, memory = 256 }
    briefer = { handler = "dailycalendar.handlers.briefer_handler", timeout = 60, memory = 256 }
    digest  = { handler = "dailycalendar.handlers.digest_handler", timeout = 30, memory = 256 }
  }
}
resource "aws_dynamodb_table" "state" {
  name         = "dailycalendar"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "PK"
  range_key    = "SK"
  attribute {
    name = "PK"
    type = "S"
  }
  attribute {
    name = "SK"
    type = "S"
  }
  ttl {
    attribute_name = "ttl"
    enabled        = true
  }
  point_in_time_recovery { enabled = true }
  deletion_protection_enabled = true
  tags                        = { "costaware:component" = "data" }
}
resource "aws_ssm_parameter" "setting" {
  for_each = {
    "features/command/enabled"  = "true"
    "features/agenda/enabled"   = "true"
    "features/briefing/enabled" = "true"
    "hours/start"               = "08:00"
    "hours/end"                 = "18:00"
    "agent/model"               = "us.amazon.nova-lite-v1:0"
  }
  name  = "/daily/dailycalendar/${each.key}"
  type  = "String"
  value = each.value
  lifecycle { ignore_changes = [value] }
  tags = { "costaware:component" = "settings" }
}
resource "aws_ssm_parameter" "iu02" {
  name  = "/daily/suite/integrations/IU-02/enabled"
  type  = "String"
  value = "true"
  lifecycle { ignore_changes = [value] }
  tags = { "costaware:component" = "settings" }
}
data "archive_file" "code" {
  type        = "zip"
  source_dir  = "${path.module}/../../src"
  output_path = "${path.module}/build/dailycalendar.zip"
  excludes    = [for f in fileset("${path.module}/../../src", "**") : f if length(regexall("(__pycache__|egg-info)", f)) > 0]
}
resource "random_password" "origin" {
  length  = 40
  special = false
}
resource "aws_iam_role" "fn" {
  for_each = local.lambdas
  name     = "dailycalendar-${each.key}"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
  tags = { "costaware:component" = each.key }
}
resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.lambdas
  name              = "/aws/lambda/dailycalendar-${each.key}"
  retention_in_days = 14
  tags              = { "costaware:component" = each.key }
}
locals {
  logs     = { for k, _ in local.lambdas : k => { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.fn[k].arn}:*" } }
  own      = { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query", "dynamodb:DeleteItem"], Resource = aws_dynamodb_table.state.arn }
  settings = { Effect = "Allow", Action = ["ssm:GetParametersByPath"], Resource = ["${local.ssm}/daily/dailycalendar*", "${local.ssm}/daily/dailydocuments*", "${local.ssm}/daily/suite/integrations*", "${local.ssm}/daily/dailynotes*"] }
  # Read only Fred's notes and file index; write only to DailyNotes' phone queue
  read_notes = { Effect = "Allow", Action = ["dynamodb:Query"], Resource = [data.aws_dynamodb_table.notes.arn, data.aws_dynamodb_table.docs.arn],
  Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["USER#fred"] } } }
  phone_q = { Effect = "Allow", Action = ["dynamodb:PutItem"], Resource = data.aws_dynamodb_table.notes.arn,
  Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["REMIND#fred"] } } }
  model = { Effect = "Allow", Action = ["bedrock:InvokeModel"], Resource = ["arn:aws:bedrock:*::foundation-model/amazon.nova-lite-v1:0",
  "arn:aws:bedrock:us-east-1:${local.account}:inference-profile/us.amazon.nova-lite-v1:0"] }
  emit = { Effect = "Allow", Action = ["events:PutEvents"], Resource = data.aws_cloudwatch_event_bus.suite.arn }
  policies = {
    api     = [local.own, local.settings, local.read_notes, local.model, local.emit]
    inbox   = [local.own, local.settings, local.read_notes, local.emit]
    briefer = [local.own, local.settings, local.read_notes, local.phone_q]
    digest  = [local.own, local.settings, local.read_notes]
  }
}
resource "aws_iam_role_policy" "fn" {
  for_each = local.lambdas
  name     = "dailycalendar-${each.key}"
  role     = aws_iam_role.fn[each.key].id
  policy   = jsonencode({ Version = "2012-10-17", Statement = concat(local.policies[each.key], [local.logs[each.key]]) })
}
resource "aws_lambda_function" "fn" {
  for_each         = local.lambdas
  function_name    = "dailycalendar-${each.key}"
  role             = aws_iam_role.fn[each.key].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = each.value.handler
  filename         = data.archive_file.code.output_path
  source_code_hash = data.archive_file.code.output_base64sha256
  timeout          = each.value.timeout
  memory_size      = each.value.memory
  environment {
    variables = merge(
      { TABLE_NAME = aws_dynamodb_table.state.name, NOTES_TABLE = var.notes_table, DOCS_TABLE = var.docs_table, BUS_NAME = var.suite_bus_name },
      each.key == "api" ? { ORIGIN_SECRET = random_password.origin.result } : {}
    )
  }
  depends_on = [aws_cloudwatch_log_group.fn]
  tags       = merge({ "costaware:component" = each.key }, each.key == "digest" ? module.dailytask.lambda_tags["digest"] : {})
}
resource "aws_lambda_function_url" "api" {
  function_name      = aws_lambda_function.fn["api"].function_name
  authorization_type = "NONE"
}
resource "terraform_data" "url_invoke" {
  triggers_replace = [aws_lambda_function.fn["api"].arn, aws_lambda_function_url.api.url_id]
  provisioner "local-exec" {
    command     = "env -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY AWS_PROFILE=${var.aws_profile} ../../.venv/bin/python ../../scripts/grant-url-invoke.py dailycalendar-api"
    working_dir = path.module
  }
}
# ---------- Briefer: every 5 minutes ----------
resource "aws_iam_role" "scheduler" {
  name = "dailycalendar-scheduler"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole",
    Condition = { StringEquals = { "aws:SourceAccount" = local.account } } }]
  })
  tags = { "costaware:component" = "briefer" }
}
resource "aws_iam_role_policy" "scheduler" {
  name   = "invoke-briefer"
  role   = aws_iam_role.scheduler.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.fn["briefer"].arn }] })
}
resource "aws_scheduler_schedule" "briefer" {
  name                = "dailycalendar-briefer"
  schedule_expression = "rate(5 minutes)"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.fn["briefer"].arn
    role_arn = aws_iam_role.scheduler.arn
    retry_policy { maximum_retry_attempts = 0 }
  }
}
# ---------- Events in: a meeting found in a note (IU-02) ----------
resource "aws_cloudwatch_event_rule" "inbox" {
  name           = "dailycalendar-inbox"
  event_bus_name = var.suite_bus_name
  event_pattern  = jsonencode({ "detail-type" = ["note.meeting.detected"], source = ["dailynotes"] })
  tags           = { "costaware:component" = "inbox" }
}
resource "aws_cloudwatch_event_target" "inbox" {
  rule           = aws_cloudwatch_event_rule.inbox.name
  event_bus_name = var.suite_bus_name
  arn            = aws_lambda_function.fn["inbox"].arn
}
resource "aws_lambda_permission" "inbox" {
  statement_id  = "suite-bus"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn["inbox"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.inbox.arn
}
module "dailytask" {
  source          = "../modules/dailytaskable" # copy of the DailyTasks dailytaskable module, v1.0.1
  app             = "dailycalendar"
  repo            = "DailyCalendar"
  registry_bucket = var.registry_bucket
  tasks = {
    "digest" = {
      title       = "Today's calendar"
      lambda_name = "dailycalendar-digest"
      when        = { on = ["mac-login", "daily"] }
      timeout     = 30
      keep_days   = 90
    }
  }
}
