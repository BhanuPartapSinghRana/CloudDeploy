# AWS delivery runbook

Use this path only after approving the [costs](COSTS.md). No cloud account is needed for local tests. The repository ships with no AWS keys and cannot publish from the workflow until it is explicitly enabled.

## 1. Prepare the operator and state

Use a dedicated AWS account or isolated sandbox, an authorized short-lived AWS CLI session, Terraform 1.14, Python 3.12, Helm 3 and kubectl. The provisioning identity becomes the initial EKS administrator. Retain a controlled recovery role. The default API is private. Supply a VPN, routed private access and security group access on TCP 443 from your operator and runner, or set fixed trusted public egress /32s for both. Do not add broad public address ranges.

The default backend is local for credential-free validation. Before a shared apply, configure existing encrypted versioned state storage, access control and locking. For example add a private `infra/backend.tf` for an existing S3 bucket. Replace example values and use a unique state key. Never commit credentials or plans.

```hcl
terraform {
  backend "s3" {
    bucket       = "your-existing-state-bucket"
    key          = "clouddeploy/platform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}
```

Copy `infra/terraform.tfvars.example` to ignored `infra/terraform.tfvars`. Match the exact GitHub OIDC subject. New GitHub.com repositories use immutable IDs as described in the [GitHub OIDC reference](https://docs.github.com/en/actions/reference/security/oidc). Obtain the new format with the following command.

```sh
gh api repos/OWNER/CloudDeploy --jq '"\(.owner.login)@\(.owner.id)/\(.name)@\(.id)"'
```

Use this result as `github_repository` for immutable subjects. Use `OWNER/CloudDeploy` only for legacy subjects. Set `existing_oidc_provider_arn` if the AWS account already has a token.actions.githubusercontent.com provider. Confirm the provider audience includes sts.amazonaws.com. The sample targets [EKS 1.35](https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html). Check regional support, the Metrics Server add-on and available PostgreSQL 16 versions before applying. Choose `ha = true` for a second NAT, a third worker and Multi-AZ RDS.

## 2. Validate and provision

```sh
python scripts/infrastructure.py validate
aws sts get-caller-identity
python scripts/infrastructure.py plan
terraform -chdir=infra show clouddeploy.tfplan
```

Validation uses a mocked provider for plan tests. The real plan reads AWS data. Review IAM, change and cost estimates, state location and the exact target account before continuing. The following commands create **billable resources**. Replace ACCOUNT_ID with the reviewed 12-digit account ID. Applying the saved plan is noninteractive.

```sh
python scripts/infrastructure.py apply --confirm-account ACCOUNT_ID
python scripts/infrastructure.py bootstrap --confirm-account ACCOUNT_ID
export KUBECONFIG="$PWD/.local/eks"
python scripts/monitor.py install --eks-context clouddeploy-eks
terraform -chdir=infra output
```

PowerShell uses `$env:KUBECONFIG="$PWD\.local\eks"`. Bootstrap fetches the RDS-managed administrator password from Secrets Manager, uses a temporary credential and client pod in a dedicated admin namespace, then deletes them. The SQL creates one login and database per environment, with an independent random API token. Each runtime Secret is provided to the app outside Helm. The bootstrap skips databases with an existing runtime Secret. For a partial SQL failure, reconcile existing roles and databases before retrying. The bootstrap assumes a fresh RDS instance. It does not rotate existing credentials.

Database traffic uses required TLS. For production, mount the appropriate [Amazon RDS trust bundle](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html) and set libpq to verify-full with the corresponding sslrootcert path. The demonstration shares a cluster and database instance. Use separate accounts, state, networks and instances if production requires stronger isolation. The HPA scales pods only. Plan worker capacity, persistent monitoring storage and paging integration separately. Control-plane logs go to CloudWatch with 30-day retention. Set retention on RDS-exported log groups per policy.

## 3. Configure GitHub

Create **development**, **staging** and **production** environments. Limit all three to protected main. Require reviewers for staging and production where supported. Restrict who can modify workflows, environment policies and the default branch. In a private repository, verify these features are available on the account plan before enabling the release path. For each environment set its own environment **variable** `DEPLOY_ROLE_ARN` from the corresponding Terraform roles output.

| Repository variable | Value |
| --- | --- |
| AWS_REGION | Terraform region output |
| ECR_REPOSITORY | Complete Terraform repository output, ending in /clouddeploy/api |
| PUBLISH_ROLE_ARN | roles.publish |
| AWS_ENABLED | Set to the string true only after all prerequisites are ready |

Provide a dedicated ephemeral, trusted, self-hosted Linux runner labeled `clouddeploy` with AWS CLI v2, kubectl, Helm 3, Python 3.12, Git, Bash and access to the configured EKS endpoint. Restrict its runner group to the main delivery workflow. Never run untrusted PR code there. GitHub-hosted jobs handle validation, image creation and publishing. OIDC credentials expire after the job. Do not configure long-lived AWS keys. GitHub-hosted jobs can consume included minutes and artifact storage.

## 4. Deploy and verify

A push to main validates and deploys development when enabled. Dispatch the workflow on main for staging or production. Select the same main SHA for promotion. The workflow reuses an existing immutable tag when present. ECR scanning is enabled. Configure a vulnerability approval policy before production. GitHub Actions downloads the image artifact produced by the tested build when publishing a new SHA. The separate tools repository is available for internal tooling and is initially empty.

By default the app remains internal. Use `kubectl -n clouddeploy-development port-forward svc/clouddeploy 8081:80`. For a private HTTPS endpoint, install a supported ingress controller and authentication gateway and issue a TLS secret in the target namespace. Commit environment-specific non-secret overrides as `helm/site/production.yaml` or the equivalent filename for other environments. The workflow automatically reads this file. Example for an existing controller

```yaml
ingress:
  enabled: true
  className: internal
  host: clouddeploy.example.org
  tlsSecret: clouddeploy-tls
```

Verify a real request from the authorized network and check monitoring after the first release.

```sh
kubectl -n clouddeploy-development get deploy,pods,hpa,svc
helm history clouddeploy -n clouddeploy-development
python scripts/monitor.py check --eks-context clouddeploy-eks
```

The automatic verifier checks the Kubernetes rollout, version, readiness and an API database read through the service. Validate DNS, gateway policy and TLS separately if ingress is in use. To recover manually, review history and choose a known-good revision. Check schema compatibility first.

```sh
helm rollback clouddeploy REVISION -n clouddeploy-production --wait --timeout 6m
kubectl rollout status deploy/clouddeploy -n clouddeploy-production
```

## 5. Teardown

Disable AWS_ENABLED, stop deliveries and take required backups. Set `db_deletion_protection = false` and a unique `final_snapshot_identifier` in the tfvars, plan, review and apply that change. Confirm RDS has applied the protection change. The following cleanup removes deployments, project namespaces and **all images** from the two Terraform-owned ECR repositories. Use it only in the designated deployment after confirming the AWS account. Remove externally managed ingress resources and wait for load balancers to detach before deleting networking.

```sh
python scripts/infrastructure.py cleanup --confirm-account ACCOUNT_ID
python scripts/infrastructure.py destroy --confirm-account ACCOUNT_ID
terraform -chdir=infra state list
```

Terraform destroy requests interactive confirmation. The final RDS snapshot is deliberately retained. After verifying backup policy, delete that named snapshot if approved, check retained automatic backups, RDS CloudWatch log groups, retained volumes and external load balancers. Remove any dedicated runner, DNS records, GitHub settings and local kubeconfig. A shared OIDC provider passed by ARN and a shared state backend remain outside this teardown. Check billing after metering catches up.
