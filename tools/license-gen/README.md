# APIMon License Generator (Private Tool)

This tool is **not shipped** in the APIMon wheel or Docker image. It creates Ed25519 keypairs and signs offline license keys.

## 1. Generate a keypair (once, offline)

```bash
cd tools/license-gen
python license_gen.py keygen --private-key-out ../../license_private.key --public-key-out ../../license_public.key
```

- `license_private.key` must stay offline and **never** be committed or shipped.
- Set the public key on the customer's APIMon server (environment or `.env`):
  ```dotenv
  APIMON_LICENSE_PUBLIC_KEY=<contents of license_public.key>
  ```
- Without a configured public key, APIMon runs in 14-day Starter-equivalent trial mode.

## 2. Issue a license

```bash
python license_gen.py issue --private-key ../../license_private.key \
  --customer "Acme Corp" --email ops@acme.com --plan pro --out ../../acme.license
```

Plan defaults:

| Plan | Projects | Endpoints | SDK apps | Retention | Features |
|---|---|---|---|---|---|
| Starter | 1 | 50 | 1 | 14 days | — |
| Pro | 5 | 500 | 5 | 90 days | `white_label`, `api_access` |
| Business | unlimited (`-1`) | unlimited | unlimited | 365 days | all features |

Override limits or features per deal:

```bash
python license_gen.py issue --private-key ../../license_private.key --customer "Acme" --email ops@acme.com \
  --plan pro --projects 10 --endpoints 1200 --support-until 2027-12-31 --out acme.license
```

Use `--features white_label,api_access,-priority_support` to toggle flags. Flags: `white_label`, `api_access`, `sso`, `priority_support`.

## 3. Install in APIMon

Dashboard → **Settings → License** → paste the key → **Install license**.

The key is verified fully offline against the embedded public key and stored encrypted at rest. Existing monitoring data is never deleted or stopped when limits are reached; only additions are blocked with an upgrade message.

## Security notes

- Signing uses Ed25519 over a canonical JSON payload (`APIMON1.<base64url payload>.<base64url signature>`).
- Back up the private key securely; anyone holding it can mint licenses.
- Describes a determined user bypassing offline checks in Python; keep a clear commercial license and don't degrade honest customers.
