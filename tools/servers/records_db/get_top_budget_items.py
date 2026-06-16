# records_db/get_top_budget_items.py

def get_top_budget_items(top_n: int = 3) -> list[dict]:
    """
    Return the top N records sorted by amount (descending).

    Args:
        top_n: how many records to return (default 3)

    Returns:
        list of top N document dicts, each with keys:
        id, title, department, status, amount, date, content
    """
    ...
