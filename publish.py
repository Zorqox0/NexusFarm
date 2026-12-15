"""One scheduled video per explicit user confirmation. No background retries."""

import datetime as dt
import json, urllib.request, urllib.error, urllib.parse
from ipaddress import ip_address


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def graphql(secret, query, variables):
    if not secret or not secret.isascii() or not secret.isprintable():
        raise ValueError("Clé Buffer manquante ou invalide.")
    request = urllib.request.Request(
        "https://api.buffer.com",
        data=json.dumps(dict(query=query, variables=variables)).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + secret,
        },
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=45) as res:
            obj = json.load(res)
    except urllib.error.HTTPError as e:
        raise ValueError(
            "Buffer HTTP "
            + str(e.code)
            + ". Vérifie les droits et la file Buffer avant de réessayer."
        ) from None
    except (OSError, ValueError):
        raise ValueError(
            "Réponse incertaine. Vérifie la file Buffer avant de réessayer."
        ) from None
    if obj.get("errors"):
        raise ValueError(obj["errors"][0]["message"][:400])
    return obj["data"]


def channels(secret):
    orgs = graphql(secret, "{account{organizations{id}}}", {})["account"][
        "organizations"
    ]
    found = []
    for org in orgs:
        query = (
            "{channels(input:{organizationId:"
            + json.dumps(org["id"])
            + "}){id name displayName service isQueuePaused}}"
        )
        for c in graphql(secret, query, {})["channels"]:
            if c["service"].lower() in ("instagram", "tiktok"):
                found.append(c)
    return found


def payload(d):
    when = dt.datetime.fromisoformat(d["due"].replace("Z", "+00:00"))
    if when.tzinfo is None or when <= dt.datetime.now(dt.timezone.utc):
        raise ValueError("Date future requise.")
    url = d["url"].strip()
    parts = urllib.parse.urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or "." not in parts.hostname
        or parts.hostname.endswith((".local", ".localhost"))
    ):
        raise ValueError("URL HTTPS publique requise.")
    try:
        addr = ip_address(parts.hostname)
    except ValueError:
        addr = None
    if addr and not addr.is_global:
        raise ValueError("Adresse privée refusée.")
    service = d["service"].lower()
    meta = {"isAiGenerated": bool(d.get("ai"))}
    if service == "instagram":
        meta.update(type="reel", shouldShareToFeed=bool(d.get("feed")))
    elif service == "tiktok":
        meta.update(
            isBrandOrganic=bool(d.get("brand")), isBrandedContent=bool(d.get("paid"))
        )
    else:
        raise ValueError("Réseau indisponible")
    return dict(
        channelId=d["channel"],
        text=d["caption"],
        schedulingType="automatic",
        mode="customScheduled",
        dueAt=when.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        assets=[{"video": {"url": url}}],
        metadata={service: meta},
    )


def schedule(d):
    if d.get("confirmed") is not True:
        raise ValueError("Confirmation requise")
    body = payload(d)
    entry = next(
        (
            c
            for c in channels(d["secret"])
            if c["id"] == body["channelId"]
            and c["service"].lower() == d["service"].lower()
        ),
        None,
    )
    if not entry or entry["isQueuePaused"]:
        raise ValueError("Compte indisponible ou file en pause.")
    result = graphql(
        d["secret"],
        """mutation Plan($input: CreatePostInput!){createPost(input:$input){
    ... on PostActionSuccess {post{id}}
    ... on MutationError {message}
    }}""",
        {"input": body},
    )["createPost"]
    if not result.get("post", {}).get("id"):
        raise ValueError(
            result.get("message", "Vérifie la file Buffer avant de réessayer.")
        )
    return {"receipt": result["post"]["id"]}
