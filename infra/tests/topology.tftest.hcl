mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
}
variables {
  github_repository = "example@123/CloudDeploy@456"
}
run "private_default" {
  command = plan
  assert {
    condition     = length(aws_subnet.private) == 2 && length(aws_nat_gateway.main) == 1 && !aws_eks_cluster.main.vpc_config[0].endpoint_public_access
    error_message = "Default topology must keep EKS private across two AZs."
  }
  assert {
    condition     = !aws_db_instance.main.publicly_accessible && aws_db_instance.main.storage_encrypted && aws_db_instance.main.manage_master_user_password
    error_message = "RDS must be encrypted, private and use a managed secret."
  }
  assert {
    condition     = length(aws_eks_access_entry.delivery) == 3 && aws_ecr_repository.images["api"].image_tag_mutability == "IMMUTABLE"
    error_message = "Verify all environments and version integrity."
  }
}
run "ha" {
  command = plan
  variables {
    ha = true
  }
  assert {
    condition     = length(aws_nat_gateway.main) == 2 && aws_db_instance.main.multi_az && aws_eks_node_group.main.scaling_config[0].desired_size == 3
    error_message = "HA requires two NAT gateways, Multi-AZ RDS and three workers."
  }
}
run "reject_public_internet" {
  command = plan
  variables {
    api_cidrs = ["0.0.0.0/0"]
  }
  expect_failures = [var.api_cidrs]
}
