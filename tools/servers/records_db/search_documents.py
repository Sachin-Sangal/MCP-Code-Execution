# records_db/search_documents.py

def search_documents(query: str) -> list[dict]:
    """
    Search enterprise documents by keyword.
    Searches title, content, and department fields.

    Args:
        query: keyword or phrase to search for

    Returns:
        list of matching document dicts, each with keys:
        id, title, department, status, amount, date, content
    """
    ...
