# Release provenance and rollback

The release contains three classes of material:

1. `source-reference/`: audited source snapshot, excluding Git metadata, caches, tests and local temporary artifacts.
2. `build-context/`: isolated build inputs. AI and Business use separate runtime shared modules.
3. `runtime/`: non-secret runtime patches and the runtime `products_ai.csv` captured from the active containers.

Private runtime files such as SMTP, shipping, custom-order and provider credentials were not copied. Only private configuration templates are present under `config/`.

Rollback must retain, outside this release directory, the original container metadata, image digests, writable-layer path manifest, source archives, PostgreSQL data, Neo4j data, Qdrant data, model cache and product/Atelier image volumes. This release does not stop, rebuild, recreate or remove any original Docker object.
