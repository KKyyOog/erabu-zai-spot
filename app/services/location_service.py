"""Public location projection. Exact locations remain owner-only data."""
import unicodedata
import re

# Japan Post town-area lists, checked 2026-09-15:
# https://www.post.japanpost.jp/cgi-zip/zipcode.php?city=1465330&cmp=1&pref=46
# https://www.post.japanpost.jp/cgi-zip/zipcode.php?city=1465340&cmp=1&pref=46
PUBLIC_SETTLEMENTS = {
    "和泊町": "畦布 伊延 上手々知名 内城 大城 喜美留 国頭 後蘭 瀬名 谷山 玉城 手々知名 出花 永嶺 仁志 西原 根折 古里 皆川 和 和泊".split(),
    "知名町": "赤嶺 芦清良 余多 大津勘 上城 上平川 黒貫 久志検 竿津 下城 下平川 新城 住吉 瀬利覚 田皆 知名 徳時 正名 屋子母 屋者".split(),
}


def public_location(value, visibility="settlement"):
    if visibility != "settlement":
        # Preserve the exact pre-settlement disclosure policy for older posts.
        value = unicodedata.normalize("NFKC", str(value or ""))
        for town in PUBLIC_SETTLEMENTS:
            if town in value:
                return town
        return value if value == "島内どこでも可" else "場所は問い合わせ後に相談"
    value = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or "")))
    if value == "島内どこでも可":
        return value
    value = re.sub(r"^(?:〒)?[0-9]{3}[-ー−]?[0-9]{4}", "", value)
    value = re.sub(r"^(?:鹿児島県|大島郡|沖永良部島)+", "", value)
    town = next((town for town in PUBLIC_SETTLEMENTS if value.startswith(town)), "")
    if town:
        value = value[len(town):]
        # A profile may combine the selected town with a full street address.
        value = re.sub(r"^(?:鹿児島県|大島郡|沖永良部島)+", "", value)
        if value.startswith(town):
            value = value[len(town):]
    value = re.sub(r"^(?:大字|字)", "", value)
    for candidate_town, settlements in PUBLIC_SETTLEMENTS.items():
        if town and town != candidate_town:
            continue
        for settlement in sorted(settlements, key=len, reverse=True):
            if value.startswith(settlement):
                return f"{candidate_town} {settlement}"
    if town:
        return town
    return "場所は問い合わせ後に相談"


def public_post(record):
    result = dict(record)
    result["location"] = public_location(record.get("location"), record.get("location_visibility", "town"))
    result.pop("owner_name", None)
    return result
