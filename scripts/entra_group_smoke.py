"""Checks the Entra setup of the self-service role grant before the governance page uses it (docs/governance.md,
"Self-service role grant"). Uses the same code as the page (bebbi_bot_governance/entra.py).

Get the PEM from Key Vault (stored there base64-encoded as one line), run, delete it:

    az keyvault secret show --vault-name <kv> -n <pem-secret-name> --query value -o tsv | base64 -d > p.pem
    uv run python scripts/entra_group_smoke.py --pem p.pem --tenant <tenant id> --client-id <app id> \\
        --group <knowledge admin group id> --user <test user object id> [--other-group <group outside the AU>]
    shred -u p.pem

Expected: a token; the test user added and removed again (a remove refused right after the add is retried for up
to 25 s while Entra replicates; a test user who was a member already is left in the group); Graph refuses to list
groups and, with --other-group, to add to a group outside the administrative unit (403).
Exit code 1 if anything else happened.
"""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "image" / "site-packages"))

from bebbi_bot_governance.entra import Credential, EntraConfig, EntraError, GroupWriter

# Right after the add, Entra can refuse the remove (HTTP 403) until the new membership has replicated.
REMOVE_ATTEMPTS = 6
REMOVE_WAIT_S = 5


async def remove_with_retry(writer: GroupWriter, user: str) -> str | None:
    """Removes the user, retrying on 403; None when removed, else the last error."""
    for attempt in range(1, REMOVE_ATTEMPTS + 1):
        try:
            await writer.remove_member(user)
        except EntraError as e:
            if "HTTP 403" not in str(e) or attempt == REMOVE_ATTEMPTS:
                return f"{e} (attempt {attempt}; remove the user by hand)"
            print(f"note: remove refused (attempt {attempt}), retrying in {REMOVE_WAIT_S} s")
            await asyncio.sleep(REMOVE_WAIT_S)
        else:
            return None
    return None


async def run(args: argparse.Namespace) -> bool:
    config = EntraConfig(tenant_id=args.tenant, client_id=args.client_id, cert_file=args.pem, group_id=args.group)
    writer = GroupWriter(config, Credential.from_file(args.pem))
    print(f"certificate {writer.credential.thumbprint} (compare with the app registration)")
    ok = True

    def result(name: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        ok = ok and passed
        print(f"{'OK  ' if passed else 'FAIL'} {name}{': ' + detail if detail else ''}")

    try:
        await writer._access_token()
        result("token", True)
    except EntraError as e:
        result("token", False, str(e))
        return False

    # The raw call first: add_member hides whether the user was a member already.
    member = {"@odata.id": f"{config.graph_url}/directoryObjects/{args.user}"}
    status, body = await writer._graph("POST", f"/groups/{args.group}/members/$ref", member)
    if status == 400 and "already exist" in body:
        print("note: the test user is a member already; they stay in the group (removal not tested)")
        result("add to the group", True, "member already")
    else:
        result("add to the group", status == 204, f"HTTP {status} {body[:300]}".strip())
        if status == 204:
            error = await remove_with_retry(writer, args.user)
            result("remove from the group", error is None, error or "")

    status, _ = await writer._graph("GET", "/groups?$top=1&$select=id")
    result("listing groups is refused", status == 403, f"HTTP {status}")

    if args.other_group:
        try:
            await writer.add_member(args.user, args.other_group)
            result("adding to a group outside the AU is refused", False, "it was added: remove the user by hand")
        except EntraError as e:
            result("adding to a group outside the AU is refused", "HTTP 403" in str(e), str(e))
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pem", required=True, help="PEM file with the private key and the certificate")
    parser.add_argument("--tenant", required=True, help="directory (tenant) id")
    parser.add_argument(
        "--client-id", required=True, help="application (client) id of the provisioning app registration"
    )
    parser.add_argument("--group", required=True, help="object id of the knowledge admin group")
    parser.add_argument("--user", required=True, help="object id of a test user")
    parser.add_argument("--other-group", help="object id of a group outside the administrative unit")
    sys.exit(0 if asyncio.run(run(parser.parse_args())) else 1)


if __name__ == "__main__":
    main()
