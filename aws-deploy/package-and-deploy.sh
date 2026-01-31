#!/bin/bash
set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  Shopify Order Intelligence Deployer  ${NC}"
echo -e "${GREEN}  (Full Agent with AI Analysis)        ${NC}"
echo -e "${GREEN}========================================${NC}"
echo ""

# Get script directory
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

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
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
REGION=$(aws configure get region)
echo "  Account: $ACCOUNT_ID"
echo "  Region: $REGION"
echo ""

# Get parameters
read -p "Stack name [shopify-intel-full]: " STACK_NAME
STACK_NAME=${STACK_NAME:-shopify-intel-full}

read -p "Instance type [t3.medium]: " INSTANCE_TYPE
INSTANCE_TYPE=${INSTANCE_TYPE:-t3.medium}

# API Keys
echo ""
echo -e "${YELLOW}API Keys (stored securely in SSM Parameter Store):${NC}"
read -p "Anthropic API Key: " ANTHROPIC_KEY
if [ -z "$ANTHROPIC_KEY" ]; then
    echo -e "${RED}Error: Anthropic API key is required${NC}"
    exit 1
fi

read -p "Shopify Store URL (e.g., mystore.myshopify.com): " SHOPIFY_URL
if [ -z "$SHOPIFY_URL" ]; then
    echo -e "${RED}Error: Shopify Store URL is required${NC}"
    exit 1
fi

read -p "Shopify Access Token: " SHOPIFY_TOKEN
if [ -z "$SHOPIFY_TOKEN" ]; then
    echo -e "${RED}Error: Shopify Access Token is required${NC}"
    exit 1
fi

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

# Step 1: Package the code
echo ""
echo -e "${GREEN}Step 1: Packaging application code...${NC}"

PACKAGE_DIR="$SCRIPT_DIR/package"
rm -rf "$PACKAGE_DIR"
mkdir -p "$PACKAGE_DIR"

# Copy all necessary files
cp -r "$PROJECT_ROOT/web_app" "$PACKAGE_DIR/"
cp -r "$PROJECT_ROOT/tools" "$PACKAGE_DIR/"
cp -r "$PROJECT_ROOT/agents" "$PACKAGE_DIR/"
cp -r "$PROJECT_ROOT/models" "$PACKAGE_DIR/"
cp -r "$PROJECT_ROOT/prompts" "$PACKAGE_DIR/" 2>/dev/null || mkdir -p "$PACKAGE_DIR/prompts"
cp "$PROJECT_ROOT/config.py" "$PACKAGE_DIR/"
cp "$PROJECT_ROOT/requirements.txt" "$PACKAGE_DIR/" 2>/dev/null || echo "# Generated requirements" > "$PACKAGE_DIR/requirements.txt"

# Create storage directory
mkdir -p "$PACKAGE_DIR/storage"

# Create tarball
cd "$SCRIPT_DIR"
tar -czf app-package.tar.gz -C package .
echo -e "${GREEN}✓ Created app-package.tar.gz${NC}"

# Step 2: Create S3 bucket for code
echo ""
echo -e "${GREEN}Step 2: Uploading to S3...${NC}"

S3_BUCKET="shopify-intel-deploy-$ACCOUNT_ID-$REGION"
aws s3 mb "s3://$S3_BUCKET" 2>/dev/null || true
aws s3 cp app-package.tar.gz "s3://$S3_BUCKET/app-package.tar.gz"
echo -e "${GREEN}✓ Uploaded to s3://$S3_BUCKET/app-package.tar.gz${NC}"

# Step 3: Store API keys in SSM Parameter Store
echo ""
echo -e "${GREEN}Step 3: Storing API keys in SSM Parameter Store...${NC}"

aws ssm put-parameter \
    --name "/$STACK_NAME/anthropic-api-key" \
    --value "$ANTHROPIC_KEY" \
    --type SecureString \
    --overwrite

aws ssm put-parameter \
    --name "/$STACK_NAME/shopify-store-url" \
    --value "$SHOPIFY_URL" \
    --type String \
    --overwrite

aws ssm put-parameter \
    --name "/$STACK_NAME/shopify-access-token" \
    --value "$SHOPIFY_TOKEN" \
    --type SecureString \
    --overwrite

echo -e "${GREEN}✓ API keys stored securely${NC}"

# Step 4: Deploy CloudFormation
echo ""
echo -e "${YELLOW}Deploying with:${NC}"
echo "  Stack Name: $STACK_NAME"
echo "  Instance Type: $INSTANCE_TYPE"
echo "  Key Pair: $KEY_PAIR"
echo "  VPC: $VPC_ID"
echo "  Subnet: $SUBNET_ID"
echo "  Allowed IP: $ALLOWED_IP"
echo "  S3 Bucket: $S3_BUCKET"
echo ""

read -p "Continue? (y/n) " -n 1 -r
echo
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Cancelled."
    exit 0
fi

echo ""
echo -e "${GREEN}Step 4: Deploying CloudFormation stack...${NC}"

aws cloudformation create-stack \
    --stack-name "$STACK_NAME" \
    --template-body file://cloudformation-full.yaml \
    --parameters \
        ParameterKey=InstanceType,ParameterValue="$INSTANCE_TYPE" \
        ParameterKey=KeyPairName,ParameterValue="$KEY_PAIR" \
        ParameterKey=VpcId,ParameterValue="$VPC_ID" \
        ParameterKey=SubnetId,ParameterValue="$SUBNET_ID" \
        ParameterKey=AllowedIP,ParameterValue="$ALLOWED_IP" \
        ParameterKey=S3Bucket,ParameterValue="$S3_BUCKET" \
        ParameterKey=StackNameParam,ParameterValue="$STACK_NAME" \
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

# Cleanup
rm -rf "$PACKAGE_DIR"
rm -f app-package.tar.gz

echo ""
echo -e "${YELLOW}Next Steps:${NC}"
echo "1. Wait 3-5 minutes for the container to start"
echo "2. Open the Web UI URL in your browser"
echo "3. The browser stream will show in the left panel"
echo "4. Navigate through Shiprocket to capture workflow"
echo ""
echo -e "${GREEN}Tip: Check container status via SSH:${NC}"
echo "  docker logs -f shopify-intel"
