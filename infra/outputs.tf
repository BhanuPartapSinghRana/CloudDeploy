output "repository" {
  value = aws_ecr_repository.images["api"].repository_url
}
output "roles" {
  value = { for k, r in aws_iam_role.github : k => r.arn }
}
output "cluster" {
  value = aws_eks_cluster.main.name
}
output "region" {
  value = var.region
}
output "db_host" {
  value = aws_db_instance.main.address
}
output "db_secret_arn" {
  value = aws_db_instance.main.master_user_secret[0].secret_arn
}
