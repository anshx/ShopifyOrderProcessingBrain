#!/bin/bash
set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  Shopify Order Intelligence Deployer  ${NC}"
echo -e "${GREEN}========================================${NC}"
echo ""

# Check AWS CLI
if ! command -v aws &> /dev/null; then
    echo -e "${RED}Error: AWS CLI is not installed${NC}"
    echo "Install it from: https://aws.amazon.com/cli/"
    exit 1
fi

# Check if logged in
if ! aws sts get-caller-identity &> /dev/null; then
    echo -e "${RED}Error: Not logged into AWS${NC}"
    echo "Run: aws configure"
    exit 1
fi

echo -e "${GREEN}✓ AWS CLI configured${NC}"
echo ""

# Get parameters
read -p "Stack name [shopify-intel-browser]: " STACK_NAME
STACK_NAME=${STACK_NAME:-shopify-intel-browser}

read -p "Instance type [t3.medium]: " INSTANCE_TYPE
INSTANCE_TYPE=${INSTANCE_TYPE:-t3.medium}

# Get key pairs
echo ""
echo "Available Key Pairs:"
aws ec2 describe-key-pairs --query 'KeyPairs[*].KeyName' --output table
echo ""
read -p "Key pair name: " KEY_PAIR

if [ -z "$KEY_PAIR" ]; then
    echo -e "${RED}Error: Key pair is required${NC}"
    exit 1
fi

# Get VPCs
echo ""
echo "Available VPCs:"
aws ec2 describe-vpcs --query 'Vpcs[*].[VpcId,Tags[?Key==`Name`].Value|[0]]' --output table
echo ""
read -p "VPC ID: " VPC_ID

if [ -z "$VPC_ID" ]; then
    echo -e "${RED}Error: VPC ID is required${NC}"
    exit 1
fi

# Get Subnets
echo ""
echo "Available Subnets in VPC $VPC_ID:"
aws ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC_ID" --query 'Subnets[*].[SubnetId,AvailabilityZone,Tags[?Key==`Name`].Value|[0]]' --output table
echo ""
read -p "Subnet ID (must be public): " SUBNET_ID

if [ -z "$SUBNET_ID" ]; then
    echo -e "${RED}Error: Subnet ID is required${NC}"
    exit 1
fi

# Get allowed IP
echo ""
read -p "Your IP for access (or 0.0.0.0/0 for all) [0.0.0.0/0]: " ALLOWED_IP
ALLOWED_IP=${ALLOWED_IP:-0.0.0.0/0}

echo ""
echo -e "${YELLOW}Deploying with:${NC}"
echo "  Stack Name: $STACK_NAME"
echo "  Instance Type: $INSTANCE_TYPE"
echo "  Key Pair: $KEY_PAIR"
echo "  VPC: $VPC_ID"
echo "  Subnet: $SUBNET_ID"
echo "  Allowed IP: $ALLOWED_IP"
echo ""

read -p "Continue? (y/n) " -n 1 -r
echo
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Cancelled."
    exit 0
fi

# Deploy
echo ""
echo -e "${GREEN}Deploying CloudFormation stack...${NC}"

aws cloudformation create-stack \
    --stack-name "$STACK_NAME" \
    --template-body file://cloudformation.yaml \
    --parameters \
        ParameterKey=InstanceType,ParameterValue="$INSTANCE_TYPE" \
        ParameterKey=KeyPairName,ParameterValue="$KEY_PAIR" \
        ParameterKey=VpcId,ParameterValue="$VPC_ID" \
        ParameterKey=SubnetId,ParameterValue="$SUBNET_ID" \
        ParameterKey=AllowedIP,ParameterValue="$ALLOWED_IP" \
    --capabilities CAPABILITY_NAMED_IAM

echo ""
echo -e "${YELLOW}Waiting for stack creation (this takes 5-10 minutes)...${NC}"

aws cloudformation wait stack-create-complete --stack-name "$STACK_NAME"

echo ""
echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  Deployment Complete!                  ${NC}"
echo -e "${GREEN}========================================${NC}"
echo ""

# Get outputs
echo "Stack Outputs:"
aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    --query 'Stacks[0].Outputs[*].[OutputKey,OutputValue]' \
    --output table

echo ""
echo -e "${YELLOW}Next Steps:${NC}"
echo "1. Wait 2-3 minutes for the container to start"
echo "2. Open the Browser Stream URL in your browser"
echo "3. Update your UI with the Agent WebSocket URL"
echo ""
echo -e "${GREEN}Tip: Check container status via SSH:${NC}"
echo "  docker logs -f browser-agent"
