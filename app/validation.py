import re
import unicodedata


CONTACT_METHODS = ("LINE", "メール", "電話", "その他")


def contact_input_error(data, required=False):
    method = data.get("contact_method", "").strip()
    value = unicodedata.normalize("NFKC", data.get("contact_value", "")).strip()
    if not (required or method or value):
        return None
    if method not in CONTACT_METHODS or not value:
        return "連絡方法を選び、連絡先を入力してください。"
    if method == "電話" and (
        not re.fullmatch(r"\+?[0-9() -]+", value)
        or not 7 <= sum(character.isdigit() for character in value) <= 15
    ):
        return "電話番号を確認してください。"
    if method == "メール" and not re.fullmatch(r"[^\s@<>]+@[^\s@<>.]+(?:\.[^\s@<>.]+)+", value):
        return "メールアドレスを確認してください。"
    return None


def first_overlong_field(data, limits):
    """Return the first field whose string value exceeds its configured limit."""
    for field, max_length in limits.items():
        value = data.get(field, "")
        if value is not None and len(str(value)) > max_length:
            return field, max_length
    return None
