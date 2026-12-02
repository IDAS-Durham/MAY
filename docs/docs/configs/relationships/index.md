# Relationships

Builds agent networks after venue allocation is complete. Two separate pipelines are configured here: social networks (friendship/contact graphs) and romantic relationships (sexual orientation and relationship status).

| File | Purpose |
|---|---|
| [`social_networks.yaml`](social-networks.md) | Defines one or more social contact networks using a `networks:` list; each entry specifies pool type, algorithm, contact counts, and constraints |
| [`romantic_relationships.yaml`](romantic-relationships.md) | Sexual orientation and relationship status for existing cohabiting couples; per-area census marginals raked against a national prior, or YAML-only probabilities |
