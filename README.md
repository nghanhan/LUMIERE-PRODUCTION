# LUMIÈRE isolated production release

This directory is an independent release candidate. The original workspace is not a build context for this release.

- Local-only port: `28080`
- Compose project: `lumiere-production-release`
- Payment configuration: COD and SePay only; VNPay disabled by configuration.
- AI provider policy is disabled in the local example and enabled only through private VPS configuration.
- AI and Business each retain their own runtime `shared` package; they are intentionally not merged.

The release has not been built or started. Database, Neo4j, Qdrant and image volumes are intentionally new named volumes until an approved restore plan is executed.
