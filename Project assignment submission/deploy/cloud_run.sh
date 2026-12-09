#!/usr/bin/env bash
# Alternative deployment: Google Cloud Run (serverless container). Requires gcloud auth + a project.
set -euo pipefail
PROJECT=${1:?usage: deploy/cloud_run.sh <gcp-project> [region]}
REGION=${2:-us-west1}
gcloud builds submit --project "$PROJECT" --tag "gcr.io/$PROJECT/agentshield" .
gcloud run deploy agentshield --project "$PROJECT" --region "$REGION" \
  --image "gcr.io/$PROJECT/agentshield" --port 7860 --memory 1Gi --allow-unauthenticated
