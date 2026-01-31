# Deploy Full Agent to AWS

This deploys the complete Shopify Order Intelligence agent to AWS EC2, including:
- Browser streaming via noVNC
- API intelligence (Shopify API analysis)
- AI analysis (Claude via Anthropic API)
- Real-time workflow stitching

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        YOUR BROWSER                              │
│  ┌────────────────────────────┬────────────────────────────┐    │
│  │     Browser Stream         │      AI Chat Interface     │    │
│  │     (noVNC iframe)         │      (WebSocket)           │    │
│  │                            │                            │    │
│  │  User clicks & navigates   │  • Analysis progress       │    │
│  │  in embedded browser       │  • Findings in real-time   │    │
│  │                            │  • Workflow summary        │    │
│  └────────────────────────────┴────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┘
                    │                           │
                    │ Port 6080                 │ Port 8000
                    ▼                           ▼
┌─────────────────────────────────────────────────────────────────┐
│                        AWS EC2                                   │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │  Docker Container                                        │    │
│  │  ┌─────────────┐  ┌─────────────┐  ┌─────────────────┐  │    │
│  │  │   Chrome    │  │   noVNC     │  │  FastAPI Server │  │    │
│  │  │   Browser   │──│  (streams)  │  │  + AI Agents    │  │    │
│  │  └─────────────┘  └─────────────┘  └─────────────────┘  │    │
│  │                                                          │    │
│  │  Agents:                                                 │    │
│  │  • API Intel Agent (Shopify analysis)                    │    │
│  │  • Browser Observer (CDP + Playwright)                   │    │
│  │  • Workflow Stitcher (combines Stage 1 + 2)             │    │
│  └─────────────────────────────────────────────────────────┘    │
│                                                                  │
│  SSM Parameter Store:                                            │
│  • /stack-name/anthropic-api-key                                │
│  • /stack-name/shopify-store-url                                │
│  • /stack-name/shopify-access-token                             │
└─────────────────────────────────────────────────────────────────┘
```

## Prerequisites

1. **AWS CLI** configured with credentials
2. **EC2 Key Pair** for SSH access
3. **API Keys**:
   - Anthropic API key (for Claude)
   - Shopify Admin API access token

## Quick Deploy

```bash
cd /path/to/shopify-order-intel/aws-deploy
chmod +x package-and-deploy.sh
./package-and-deploy.sh
```

The script will:
1. Package all application code into a tarball
2. Upload to S3
3. Store API keys securely in SSM Parameter Store
4. Deploy CloudFormation stack (EC2, Security Group, IAM Role, Elastic IP)
5. EC2 UserData script downloads code and starts Docker container

## What Gets Deployed

| Resource | Purpose |
|----------|---------|
| EC2 Instance (t3.medium) | Runs Docker container with full agent |
| Elastic IP | Stable public IP address |
| Security Group | Opens ports 22 (SSH), 6080 (noVNC), 8000 (Web UI) |
| IAM Role | Access to S3, SSM, Bedrock |
| SSM Parameters | Secure storage for API keys |
| S3 Bucket | Stores application code package |

## Accessing the Application

After deployment completes (5-10 minutes), you'll see output like:

```
Web UI URL:          http://52.x.x.x:8000
Browser Stream URL:  http://52.x.x.x:6080/vnc.html?autoconnect=true
WebSocket URL:       ws://52.x.x.x:8000/ws
SSH Command:         ssh -i my-key.pem ec2-user@52.x.x.x
```

**Main Interface**: Open the Web UI URL in your browser. The interface shows:
- Chat-like AI assistant on the right
- Embedded browser stream on the left (during Stage 2)

## How It Works

### Stage 1: API Analysis
1. Enter your Shopify store ID
2. Agent fetches orders via Shopify API
3. AI analyzes patterns, detects fulfillment apps
4. Results shown in chat interface

### Stage 2: Browser Observation
1. Browser opens automatically (visible via noVNC)
2. Navigate through Shiprocket (or detected fulfillment app)
3. Agent captures available actions on each page
4. Progress shown in chat interface

### Stage 3: Workflow Stitching
1. Click "Done - Generate Report"
2. Agent combines Shopify data with browser observations
3. Complete end-to-end order journey displayed

## Debugging

SSH into the instance:
```bash
ssh -i your-key.pem ec2-user@<EC2-IP>
```

View container logs:
```bash
docker logs -f shopify-intel
```

View individual process logs:
```bash
docker exec shopify-intel cat /var/log/fastapi.log
docker exec shopify-intel cat /var/log/chrome.log
docker exec shopify-intel cat /var/log/novnc.log
```

Restart container:
```bash
docker restart shopify-intel
```

## Cleanup

Delete the stack:
```bash
aws cloudformation delete-stack --stack-name shopify-intel-full
```

Delete SSM parameters:
```bash
aws ssm delete-parameter --name "/shopify-intel-full/anthropic-api-key"
aws ssm delete-parameter --name "/shopify-intel-full/shopify-store-url"
aws ssm delete-parameter --name "/shopify-intel-full/shopify-access-token"
```

Delete S3 bucket:
```bash
aws s3 rb s3://shopify-intel-deploy-<account-id>-<region> --force
```

## Security Recommendations

1. **Restrict AllowedIP**: Use your IP/32 instead of 0.0.0.0/0
2. **Add HTTPS**: Use ALB with ACM certificate for production
3. **Authentication**: Add login before browser access
4. **Rotate Keys**: Regularly rotate API keys in SSM

## Cost Estimate

- EC2 t3.medium: ~$30/month
- Elastic IP: Free (when attached)
- S3: < $1/month
- SSM: Free

## Files

| File | Purpose |
|------|---------|
| `package-and-deploy.sh` | Main deployment script |
| `cloudformation-full.yaml` | Full CloudFormation template |
| `cloudformation.yaml` | Browser-only template (legacy) |
| `deploy.sh` | Browser-only deploy script (legacy) |
