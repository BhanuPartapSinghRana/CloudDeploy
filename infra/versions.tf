terraform {
  required_version = ">= 1.10.0, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      Project   = "CloudDeploy"
      ManagedBy = "Terraform"
    }
  }
}
locals {
  name         = "clouddeploy"
  environments = toset(["development", "staging", "production"])
  zones        = slice(data.aws_availability_zones.available.names, 0, 2)
}
data "aws_availability_zones" "available" {
  state = "available"
  filter {
    name   = "zone-type"
    values = ["availability-zone"]
  }
}
