# One spot instance, kept alive by an auto scaling group of 1: when AWS reclaims the spot
# capacity, the group launches a replacement, which (user_data) reattaches the data volume and the
# Elastic IP and redeploys the release in service. Everything stateful is on the data volume.
resource "aws_security_group" "app" {
  name        = "${var.project}-web"
  description = "HTTP to the web app; no SSH (use SSM Session Manager)"
  vpc_id      = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "web" {
  for_each          = { http = ["tcp", 80], https = ["tcp", 443], http3 = ["udp", 443] }
  security_group_id = aws_security_group.app.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = each.value[0]
  from_port         = each.value[1]
  to_port           = each.value[1]
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.app.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

resource "aws_ebs_volume" "data" {
  availability_zone = var.availability_zone
  size              = var.data_volume_gb
  type              = "gp3"
  encrypted         = true
  tags = {
    Name = "${var.project}-data"
  }
}

resource "aws_eip" "app" {
  domain = "vpc"
  tags = {
    Name = var.project
  }
}

resource "aws_launch_template" "app" {
  name_prefix            = "${var.project}-"
  image_id               = data.aws_ssm_parameter.al2023.insecure_value
  update_default_version = true

  iam_instance_profile {
    arn = aws_iam_instance_profile.instance.arn
  }

  network_interfaces {
    associate_public_ip_address = true # outbound access until the Elastic IP is attached
    security_groups             = [aws_security_group.app.id]
    delete_on_termination       = true
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required" # IMDSv2 only
    http_put_response_hop_limit = 2          # the API container signs Bedrock calls with the instance role
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = var.root_volume_gb
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  user_data = base64encode(templatefile("${path.module}/user_data.sh.tftpl", {
    region            = var.region
    bucket            = aws_s3_bucket.data.id
    registry          = local.registry
    param_prefix      = local.param_prefix
    data_volume_id    = aws_ebs_volume.data.id
    eip_allocation_id = aws_eip.app.allocation_id
    compose_version   = var.compose_version
    compose_arch      = var.architecture == "arm64" ? "aarch64" : "x86_64"
    hosted_apps       = join(" ", var.hosted_apps)
  }))

  tag_specifications {
    resource_type = "instance"
    tags = {
      Name    = var.project
      Project = var.project
    }
  }
  tag_specifications {
    resource_type = "volume"
    tags = {
      Name    = "${var.project}-root"
      Project = var.project
    }
  }
}

resource "aws_autoscaling_group" "app" {
  name                      = var.project
  min_size                  = 0 # set desired capacity to 0 to stop paying for the instance
  max_size                  = 1
  desired_capacity          = var.initial_desired_capacity
  vpc_zone_identifier       = [data.aws_subnet.app.id] # the data volume lives in this AZ
  health_check_type         = "EC2"
  health_check_grace_period = 300
  capacity_rebalance        = false # one data volume: never run two instances at once

  mixed_instances_policy {
    instances_distribution {
      on_demand_base_capacity                  = 0
      on_demand_percentage_above_base_capacity = 0
      spot_allocation_strategy                 = "price-capacity-optimized"
    }
    launch_template {
      launch_template_specification {
        launch_template_id = aws_launch_template.app.id
        version            = "$Latest"
      }
      dynamic "override" {
        for_each = var.instance_types
        content {
          instance_type = override.value
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [desired_capacity] # stopping/starting by hand is not drift
  }
  # the first boot needs the instance permissions (volume, address, secrets)
  depends_on = [aws_iam_role_policy.instance, aws_iam_role_policy_attachment.instance]
}

# The port-80 rule became web["http"] (443 added): a rename in state, not a delete + create
moved {
  from = aws_vpc_security_group_ingress_rule.http
  to   = aws_vpc_security_group_ingress_rule.web["http"]
}
