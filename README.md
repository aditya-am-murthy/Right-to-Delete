# SimFeed Lakehouse (working title)

A privacy-aware analytics lakehouse for a social feed. It streams user-behavior events from a live Bluesky feed and a simulator through Kafka into Apache Iceberg tables, transforms them with Spark and dbt, schedules everything with Airflow, and supports verifiable deletion of a user's data. Recommender training and unlearning come later, after the foundations are complete.

Runs at $0: everything is local Docker, with no paid cloud services.

## Status

Phase 0 (scope and data contract) is approved, with one open item for Phase 1 (Bluesky terms check).

- [Scope, success criteria, deletion model, and decisions](docs/phase0-scope.md)
- [KuaiRand reference: what the dataset is and how we would use it](docs/kuairand.md)
- [User event schema](schemas/user_event.avsc)
- [Deletion request schema](schemas/deletion_request.avsc)
