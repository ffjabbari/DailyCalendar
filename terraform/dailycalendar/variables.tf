variable "aws_profile" {
  description = "AWS CLI profile for work2 (admin profile, for Terraform only)"
  type        = string
  default     = "website-deploy"
}
variable "registry_bucket" {
  description = "The DailyTasks registry bucket. Set in terraform.tfvars."
  type        = string
}
variable "suite_bus_name" {
  type    = string
  default = "daily-suite"
}
variable "notes_table" {
  description = "DailyNotes' table: read notes, write the phone queue"
  type        = string
  default     = "dailynotes"
}
variable "docs_table" {
  description = "DailyDocuments' index, read only"
  type        = string
  default     = "dailydocuments"
}
