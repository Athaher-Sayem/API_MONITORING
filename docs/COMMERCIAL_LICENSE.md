# APIMon Commercial License

Copyright © 2026 APIMon. All rights reserved.

This document summarizes the commercial terms for the self-hosted APIMon software. It is a plain-language commercial license document; where local law requires a signed agreement, the signed EULA prevails.

## 1. Grant

Subject to payment of the applicable one-time license fee and to the tier purchased, APIMon grants the licensee a perpetual, non-exclusive, non-transferable, non-sublicensable license to:

- install and run APIMon on servers owned or controlled by the licensee or its authorized hosting provider;
- use it to monitor APIs for the licensee's own products and for client projects managed by the licensee;
- customize branding (product name, logo, favicon, accent colors) and remove the "Powered by" badge when the license tier includes the `white_label` feature;
- use the bundled Python, Node.js, and Laravel SDKs inside the licensee's applications.

## 2. Tiers

| Plan | Projects | Endpoints | SDK-connected apps | Raw retention | White-label | API access | Support / updates |
|---|---|---|---|---|---|---|---|
| Starter | 1 | 50 | 1 | 14 days | No | No | Community / release notes |
| Pro | 5 | 500 | 5 | 90 days | Yes | Yes | Standard |
| Business | Unlimited | Unlimited | Unlimited | 365 days | Yes | Yes | Priority |

Limits, retention, and feature flags are encoded in each signed license key and may be adjusted for enterprise agreements using the private license generator. Going over a limit never deletes data or stops existing monitoring; it prevents adding new projects, endpoints, or SDK apps until the license is upgraded.

## 3. Trial

APIMon includes a 14-day trial at Starter limits. The trial starts on first run of a workspace. After it ends, existing endpoints and monitoring continue to function, while adding new resources requires a license. No payment information is required for the trial.

## 4. Restrictions

The licensee may not:

- resell, sublicense, rent, or redistribute APIMon or its license keys as a competing product or as a hosted multi-tenant service without a separate written OEM/reseller agreement;
- remove or alter license-verification code, copyright notices (except the "Powered by" badge where white-label is licensed), or proprietary notices;
- publish the private license-signing key or use the license generator to issue keys to third parties;
- use the software in violation of applicable law.

## 5. License keys

License keys are Ed25519-signed payloads verified fully offline by the installed APIMon software. A key identifies the customer, plan, limits, features, issue date, and optional support/update expiry. Keys are delivered electronically and may be installed through **Settings → License** or `apimon license install <key>`. A key may be re-installed on replacement servers controlled by the same licensee. Support/update expiry does not disable the perpetual right to run the licensed version; it limits access to newer releases and support.

## 6. Updates and support

Updates and support are provided according to the purchased tier and any support/update expiry in the license payload. Updates may change features, fix defects, or improve security; licensees are encouraged to back up before upgrading. Critical security fixes are recommended for all supported versions.

## 7. Data and privacy

APIMon is self-hosted. The licensee controls all repository content, endpoint data, request metrics, SDK payloads, and secrets stored in its deployment. License verification requires no network connection and transmits no telemetry. Licensee is responsible for securing backups, encryption keys, admin accounts, and any public status pages.

## 8. Warranty and liability

To the maximum extent permitted by law, the software is provided "as is" without warranties of merchantability, fitness for a particular purpose, or non-infringement. The total aggregate liability of the vendor for any claim relating to the software is limited to the license fee paid by the licensee in the twelve months preceding the claim. The vendor is not liable for indirect, incidental, special, or consequential damages, including lost profits or lost data.

## 9. Termination

This license terminates automatically if the licensee materially breaches the restrictions in Section 4. On termination the licensee must stop using the software and destroy copies, but data exports and backups may be retained for legal compliance. Sections 4, 7, 8, and 9 survive termination.

## 10. Contact

For commercial licensing, OEM/reseller agreements, invoices, or purchase orders, contact the vendor through the repository owner or your sales representative. GitHub: <https://github.com/Athaher-Sayem/API_MONITORING>.
