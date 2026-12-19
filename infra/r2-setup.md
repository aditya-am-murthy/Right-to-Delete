# Cloudflare R2 Setup

You create the account and the API token yourself. Credentials go only in a local `.env` file, which git ignores.

## 1. Create the account and enable R2

1. Sign up at https://dash.cloudflare.com.
2. Open **R2 Object Storage** in the sidebar and follow the prompt to enable it.
3. R2 may ask for a payment method. The free tier (10 GB storage, zero egress fees) is not billed unless you go over the limits. Check the current R2 pricing page before you finish.
4. Copy your **Account ID** from the R2 overview page.

## 2. Create a private bucket

1. Click **Create bucket**.
2. Name it `simfeed-raw`. This matches `R2_BUCKET_RAW` in `.env.example`.
3. Leave public access **off**. The KuaiRand license may not allow public redistribution.

## 3. Create an API token scoped to the bucket

1. In R2, open **Manage R2 API Tokens** → **Create API token**.
2. Permission: **Object Read & Write**.
3. Scope it to the `simfeed-raw` bucket only.
4. Create it. Copy the **Access Key ID** and **Secret Access Key** now. Cloudflare shows the secret only once.

## 4. Fill in your local `.env`

```bash
cp .env.example .env
```

Open `.env` in an editor and paste your values. Do not paste them into chat.

## 5. Check that the connection works

This uploads a small test file, then removes it.

```bash
echo "r2 connection test" > /tmp/r2-test.txt
scripts/upload_to_r2.sh /tmp/r2-test.txt connection-test
```

If it prints `Uploaded to s3://simfeed-raw/connection-test/r2-test.txt`, the connection works. Remove the test object in the dashboard or with the same credentials.

The upload script uses `aws s3api put-object` with checksum calculation set to `when_required`. AWS CLI 2.23 and later add default PutObject checksum headers that R2 can reject as `SignatureDoesNotMatch`, even when the token is valid.

## 6. Upload KuaiRand-1K

After you download the dataset yourself from the official source and confirm its license allows your copy:

```bash
mkdir -p data/raw
mv ~/Downloads/KuaiRand-1K.zip data/raw/
scripts/upload_to_r2.sh data/raw/KuaiRand-1K.zip kuairand/raw
```

The file stays in `data/`, which git ignores, and a copy goes to R2 under `kuairand/raw/`.

## Storage budget

- The 10 GB free tier covers the 4.3 GB zip plus about 5 GB for derived data.
- Check usage in the R2 dashboard. Delete old derived outputs before the limit.
- Keep the local copy until the cloud copy is verified.
