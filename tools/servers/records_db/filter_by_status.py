# records_db/filter_by_status.py

def filter_by_status(status: str) -> list[dict]:
    """
    Filter all records by approval status.

    Args:
        status: "approved" or "pending"

    Returns:
        list of document dicts with that status, each with keys:
        id, title, department, status, amount, date, content
    """
    ...
