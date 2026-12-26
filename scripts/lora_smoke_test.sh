#!/usr/bin/env bash
set -euo pipefail

: "${CF_ACCOUNT_ID:?export CF_ACCOUNT_ID first}"
: "${CF_API_TOKEN:?export CF_API_TOKEN first}"

BASE_MODEL="@cf/mistral/mistral-7b-instruct-v0.2-lora"
ADAPTER_DIR="${ADAPTER_DIR:-adapter}"
API="https://api.cloudflare.com/client/v4/accounts/${CF_ACCOUNT_ID}"

call() {
  local method="$1" path="$2" body="${3:-}"
  if [ -n "$body" ]; then
    curl -sS -X "$method" "${API}${path}" \
      -H "Authorization: Bearer ${CF_API_TOKEN}" \
      -H "Content-Type: application/json" \
      --data "$body"
  else
    curl -sS -X "$method" "${API}${path}" -H "Authorization: Bearer ${CF_API_TOKEN}"
  fi
}

echo "== step 0: does the free plan run the LoRA base model at all?"
call POST "/ai/run/${BASE_MODEL}" '{"messages":[{"role":"user","content":"Reply with the single word: ready"}],"max_tokens":8,"temperature":0}'
echo

echo "== step 1: create the fine-tune record"
created=$(call POST "/ai/finetunes" "{\"model\":\"${BASE_MODEL}\",\"name\":\"xen-lora-$(date +%s)\",\"description\":\"Xen Luau adapter\"}")
echo "$created"
FINETUNE_ID=$(printf '%s' "$created" | sed -n 's/.*"id":"\([^"]*\)".*/\1/p' | head -1)
if [ -z "$FINETUNE_ID" ]; then
  echo "no fine-tune id came back; stopping here" >&2
  exit 1
fi
echo "finetune id: ${FINETUNE_ID}"

echo "== step 2: upload the adapter files"
for name in adapter_config.json adapter_model.safetensors; do
  echo "-- ${name}"
  curl -sS -X POST "${API}/ai/finetunes/${FINETUNE_ID}/finetune-assets" \
    -H "Authorization: Bearer ${CF_API_TOKEN}" \
    -F "file_name=${name}" \
    -F "file=@${ADAPTER_DIR}/${name}"
  echo
done

echo "== step 3: inference through the adapter"
call POST "/ai/run/${BASE_MODEL}" "{\"messages\":[{\"role\":\"user\",\"content\":\"What does loadstring(game:HttpGet(url))() do, and how would you rewrite it readably?\"}],\"max_tokens\":300,\"temperature\":0.2,\"lora\":\"${FINETUNE_ID}\"}"
echo
echo "== done. if steps 0 to 3 all returned success, the free plan runs adapters end to end."
