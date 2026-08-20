from datetime import datetime
from typing import Any, Optional


def prompt_variables_template(template: str, variables: dict[str, str]) -> str:
    for variable, value in variables.items():
        template = template.replace(variable, value)
    return template


def prompt_template(template: str, user: Optional[Any] = None) -> str:
    user_variables = {}
    if user:
        if hasattr(user, "model_dump"):
            user = user.model_dump()
        if isinstance(user, dict):
            user_info = user.get("info", {}) or {}
            birth_date = user.get("date_of_birth")
            age = None
            if birth_date:
                try:
                    if isinstance(birth_date, str):
                        birth_date = datetime.strptime(birth_date, "%Y-%m-%d")
                    today = datetime.now()
                    age = today.year - birth_date.year - (
                        (today.month, today.day) < (birth_date.month, birth_date.day)
                    )
                except (TypeError, ValueError):
                    pass
            user_variables = {
                "name": str(user.get("name")),
                "email": str(user.get("email")),
                "location": str(user_info.get("location")),
                "bio": str(user.get("bio")),
                "gender": str(user.get("gender")),
                "birth_date": str(birth_date),
                "age": str(age),
            }

    current = datetime.now()
    formatted_date = current.strftime("%Y-%m-%d")
    formatted_time = current.strftime("%I:%M:%S %p")
    replacements = {
        "{{CURRENT_DATE}}": formatted_date,
        "{{CURRENT_TIME}}": formatted_time,
        "{{CURRENT_DATETIME}}": f"{formatted_date} {formatted_time}",
        "{{CURRENT_WEEKDAY}}": current.strftime("%A"),
        "{{USER_NAME}}": user_variables.get("name", "Unknown"),
        "{{USER_EMAIL}}": user_variables.get("email", "Unknown"),
        "{{USER_BIO}}": user_variables.get("bio", "Unknown"),
        "{{USER_GENDER}}": user_variables.get("gender", "Unknown"),
        "{{USER_BIRTH_DATE}}": user_variables.get("birth_date", "Unknown"),
        "{{USER_AGE}}": user_variables.get("age", "Unknown"),
        "{{USER_LOCATION}}": user_variables.get("location", "Unknown"),
    }
    for variable, value in replacements.items():
        template = template.replace(variable, str(value))
    return template
