import requests

BASE_URL = "http://10.10.20.11:8001"
API_TOKEN = "dstok_eyJhIjoiYWRtaW4iLCJ0IjoxNzk2NDIxNzk1fQ.yoTTtm6sQwbboDOQQvJWYbhBfoQ"

headers = {
    "Authorization": f"Bearer {API_TOKEN}"
}

# Example 2: Execute a custom raw SQL query
sql_resp = requests.get(
    f"{BASE_URL}/legislate_legislators/-/query.json",
    params={
        "sql": "SELECT party, COUNT(*) AS total FROM legislator_terms WHERE state = :st GROUP BY party",
        "st": "NH",
        "_shape": "array",
    },
    headers=headers,
)
print(sql_resp.json())
