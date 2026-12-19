# Cost estimate

Local Compose and kind require no AWS resources. The workflow can use GitHub-hosted minutes and storage. The estimates below are planning inputs in USD for 730 hours in us-east-1. These are not measured charges. Review the [AWS Pricing Calculator](https://calculator.aws/) before enabling cloud infrastructure.

| Default configuration | Example calculation | Monthly |
| --- | --- | ---: |
| [EKS standard support](https://aws.amazon.com/eks/pricing/) | 1 × 730 × $0.10 | $73.00 |
| [Linux EC2 t3.large](https://aws.amazon.com/ec2/instance-types/t3/) | 2 × 730 × $0.0835 | $121.91 |
| [NAT gateway](https://aws.amazon.com/vpc/pricing/) | 1 × 730 × $0.045 | $32.85 |
| [NAT public IPv4](https://aws.amazon.com/vpc/pricing/) | 1 × 730 × $0.005 | $3.65 |
| [PostgreSQL db.t4g.small](https://cloud-credits.org/prices/rds/db-t4g-small/us-east-1) | 1 × 730 × $0.032 | $23.36 |
| **Compute and network subtotal** | **Before storage and usage fees** | **$254.77** |

Add two 30 GiB [gp3 node volumes](https://aws.amazon.com/ebs/pricing/), 30 GiB of [RDS storage](https://aws.amazon.com/rds/postgresql/pricing/), backups and snapshots, ECR storage, Secrets Manager, CloudWatch logs, cross-AZ traffic, public egress and NAT processing. Example NAT processing in this region adds $0.045 per GB. HA adds another worker and NAT address plus Multi-AZ database charges. The subtotal excludes a runner, load balancer, DNS, monitoring persistence, taxes, burst credits, optional services and extended EKS support.

Set a budget alert before applying. Control-plane and NAT hourly charges continue when pods scale down. Use the [teardown checklist](DEPLOYMENT.md#5-teardown) to stop charges and review retained resources.
