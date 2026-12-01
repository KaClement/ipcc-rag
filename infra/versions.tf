terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Remote state in the bucket created by bootstrap/. The bucket name contains the account id, so it is
  # passed at init:  terraform init -backend-config="bucket=ipcc-rag-tfstate-<account>" -backend-config="region=eu-central-1"
  backend "s3" {
    key          = "ipcc-rag/terraform.tfstate"
    use_lockfile = true
    encrypt      = true
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      Project   = var.project
      ManagedBy = "terraform"
    }
  }
}
