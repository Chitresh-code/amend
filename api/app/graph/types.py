from typing import Literal

# DATA_MODEL.md §2.2: implemented Document-level relationship types. Shared
# between ingestion (writes these edges) and retrieval (reads them back for
# graph expansion) to avoid retrieval importing from the ingestion package.
RelationshipType = Literal["AMENDS", "SUPERSEDES", "CLARIFIES", "CONSOLIDATES", "WITHDRAWS"]
