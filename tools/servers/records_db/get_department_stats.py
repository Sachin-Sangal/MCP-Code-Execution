# records_db/get_department_stats.py

def get_department_stats(department: str) -> list[dict]:
    """
    Fetch all records for a specific department.
    Valid department names: Sales, Engineering, HR, Security, Product, Operations

    Args:
        department: exact department name (case-insensitive)

    Returns:
        list of document dicts for that department, each with keys:
        id, title, department, status, amount, date, content
    """
    ...
