# records_db — Enterprise Knowledge Base
# Available tools in this server:

from records_db.search_documents import search_documents
from records_db.get_department_stats import get_department_stats
from records_db.filter_by_status import filter_by_status
from records_db.get_top_budget_items import get_top_budget_items

# Quick reference:
# search_documents(query: str) -> list[dict]
# get_department_stats(department: str) -> list[dict]
# filter_by_status(status: str) -> list[dict]
# get_top_budget_items(top_n: int = 3) -> list[dict]
