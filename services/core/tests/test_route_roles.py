"""Each route with each role. The table is the specification, so a person can examine it.

The database does not answer in this test. So a refused role gets 403, and a request that passes
the role check changes nothing. Routes for programs have the scopes of a key: see test_api.py.
"""

import re
import uuid
from collections.abc import Callable

from conftest import claims, sign
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from prooflead.app import create_app
from prooflead.config import Settings
from prooflead.db import Role, StaffRole

OPEN = ("/health", "/v1/brand/public", "/v1/webhooks", "/api/v1", "/mcp")
LETTERS = {
    StaffRole.superadmin: "S",
    StaffRole.support: "U",
    StaffRole.operations: "P",
    StaffRole.finance: "F",
    StaffRole.compliance: "C",
}


# Customers: o owner, a admin, m member, b billing.
# Staff: S superadmin, U support, P operations, F finance, C compliance.
# Only the web app itself uses the opt-out routes, so no person has them.
TABLE = """
GET    /v1/admin/accounts                                         SUF
GET    /v1/admin/accounts/{account_id}                            SUF
PATCH  /v1/admin/accounts/{account_id}                            S
POST   /v1/admin/accounts/{account_id}/credits                    SF
DELETE /v1/admin/accounts/{account_id}/view                       SU
GET    /v1/admin/accounts/{account_id}/view                       SU
POST   /v1/admin/accounts/{account_id}/view                       SU
GET    /v1/admin/audit                                            SC
GET    /v1/admin/audit/actions                                    SC
GET    /v1/admin/audit/chain                                      SC
GET    /v1/admin/bounces                                          SF
POST   /v1/admin/bounces/{report_id}/decision                     SF
GET    /v1/admin/brand                                            S
POST   /v1/admin/brand/assets                                     S
GET    /v1/admin/brand/assets/{key}                               S
PUT    /v1/admin/brand/draft                                      S
POST   /v1/admin/brand/publish                                    S
POST   /v1/admin/brand/{brand_id}/restore                         S
GET    /v1/admin/companies                                        SP
DELETE /v1/admin/companies/{company}/logo                         S
PUT    /v1/admin/companies/{company}/logo                         S
PUT    /v1/admin/companies/{company}/parent                       SP
POST   /v1/admin/companies/{company}/parent/undo                  SP
GET    /v1/admin/companies/{company}/signals                      SP
GET    /v1/admin/company-reviews                                  SP
GET    /v1/admin/credit-changes                                   SF
POST   /v1/admin/credit-changes/{change_id}/approve               S
POST   /v1/admin/credit-changes/{change_id}/cancel                SF
GET    /v1/admin/credit-holds                                     SF
POST   /v1/admin/credit-holds/{hold_id}/release                   SF
GET    /v1/admin/fields                                           SP
POST   /v1/admin/fields                                           SP
PUT    /v1/admin/fields/reorder                                   SP
PATCH  /v1/admin/fields/{field_id}                                SP
POST   /v1/admin/fields/{field_id}/archive                        SP
POST   /v1/admin/fields/{field_id}/restore                        SP
GET    /v1/admin/gates                                            SUC
POST   /v1/admin/gates                                            SC
GET    /v1/admin/gates/people/{person_id}                         SUC
GET    /v1/admin/imports                                          SP
POST   /v1/admin/imports                                          SP
GET    /v1/admin/imports/{batch_id}                               SP
POST   /v1/admin/imports/{batch_id}/complete                      SP
POST   /v1/admin/imports/{batch_id}/dry-run                       SP
PUT    /v1/admin/imports/{batch_id}/mapping                       SP
PUT    /v1/admin/imports/{batch_id}/parts/{number}                SP
GET    /v1/admin/imports/{batch_id}/rejects                       SP
POST   /v1/admin/imports/{batch_id}/start                         SP
POST   /v1/admin/imports/{batch_id}/undo                          SP
GET    /v1/admin/jobs                                             SP
POST   /v1/admin/jobs/{job_id}/restart                            SP
GET    /v1/admin/overview                                         SUPFC
GET    /v1/admin/plans                                            SF
POST   /v1/admin/plans                                            SF
DELETE /v1/admin/plans/{version_id}                               SF
GET    /v1/admin/rates                                            SF
POST   /v1/admin/rates                                            SF
POST   /v1/admin/rates/preview                                    SF
DELETE /v1/admin/rates/{version_id}                               SF
POST   /v1/admin/search/rebuild                                   SP
GET    /v1/admin/signal-sources                                   SP
PUT    /v1/admin/signal-sources/{key}                             SP
POST   /v1/admin/signals/{signal}/remove                          SP
GET    /v1/admin/suppression                                      SUC
POST   /v1/admin/suppression                                      SUC
POST   /v1/admin/suppression/file                                 SUC
POST   /v1/admin/suppression/find                                 SUC
GET    /v1/admin/suppression/reversals                            SC
POST   /v1/admin/suppression/reversals/{reversal_id}/approve      S
POST   /v1/admin/suppression/reversals/{reversal_id}/cancel       SC
POST   /v1/admin/suppression/{entry_id}/reverse                   SC
GET    /v1/api-keys                                               oa
POST   /v1/api-keys                                               oa
DELETE /v1/api-keys/{one}                                         oa
GET    /v1/api-keys/{one}/calls                                   oa
PUT    /v1/api-keys/{one}/limit                                   oa
POST   /v1/api-keys/{one}/resume                                  oa
PUT    /v1/billing-country                                        ob
POST   /v1/bounces                                                oam
GET    /v1/bounces/{report_id}                                    oamb
GET    /v1/companies/{company}/signals                            oamb
GET    /v1/companies/{company}/tree                               oamb
GET    /v1/connections/requests/{one}                            oambSUPFC
POST   /v1/connections/requests/{one}/allow                       oa
POST   /v1/connections/requests/{one}/refuse                      oambSUPFC
POST   /v1/connections/stop
GET    /v1/credits                                                oamb
GET    /v1/credits/ledger                                         oab
GET    /v1/credits/limits                                         o
PUT    /v1/credits/limits/{user_id}                               o
GET    /v1/exports                                                oamb
POST   /v1/exports                                                oam
POST   /v1/exports/price                                          oam
GET    /v1/exports/{one}                                          oamb
POST   /v1/exports/{one}/cancel                                   oam
GET    /v1/exports/{one}/file                                     oam
GET    /v1/exports/{one}/receipt                                  oamb
GET    /v1/exports/{one}/receipt/rows                             oamb
GET    /v1/fields                                                 oambSUPFC
GET    /v1/list-audits                                            oam
POST   /v1/list-audits                                            oam
DELETE /v1/list-audits/{audit_id}                                 oam
GET    /v1/list-audits/{audit_id}                                 oam
POST   /v1/list-audits/{audit_id}/start                           oam
GET    /v1/logos/{key}                                            oambSUPFC
POST   /v1/opt-out
POST   /v1/opt-out/confirm
GET    /v1/payments                                               oab
POST   /v1/payments/cancel                                        ob
POST   /v1/payments/checkout                                      ob
GET    /v1/plans                                                  oambSUPFC
POST   /v1/price                                                  oam
GET    /v1/rates                                                  oambSUPFC
POST   /v1/reveal                                                 oam
POST   /v1/search/{entity}                                        oamb
POST   /v1/search/{entity}/counts                                 oamb
GET    /v1/search/{entity}/fields                                 oamb
GET    /v1/search/{entity}/records/{record}                       oamb
POST   /v1/search/{entity}/sentence                               oamb
POST   /v1/search/{entity}/total                                  oamb
GET    /v1/suppression                                            oamb
POST   /v1/suppression                                            oa
POST   /v1/suppression/find                                       oamb
DELETE /v1/suppression/{entry_id}                                 oa
GET    /v1/views                                                  oamb
POST   /v1/views                                                  oamb
DELETE /v1/views/{view_id}                                        oamb
PATCH  /v1/views/{view_id}                                        oamb
"""


def matrix(client: TestClient) -> dict[str, str]:
    people = {role[0]: {"acc": "a", "role": role, "staff": None, "mfa": True} for role in Role}
    people |= {
        letter: {"acc": None, "role": None, "staff": role, "mfa": True}
        for role, letter in LETTERS.items()
    }
    found = {}
    for route in iter_route_contexts(client.app.routes):  # type: ignore[attr-defined]
        path = route.path or ""
        if path.startswith(OPEN) or not isinstance(route.original_route, APIRoute):
            continue
        url = route.path_format or path
        for name in route.param_convertors or {}:
            url = url.replace(f"{{{name}}}", str(uuid.uuid4()))
        for method in sorted(route.methods or ()):
            found[f"{method} {path}"] = "".join(
                letter
                for letter, changes in people.items()
                if client.request(
                    method,
                    url,
                    json=None if method == "GET" else {},
                    headers={"authorization": f"Bearer {sign(claims(**changes))}"},
                ).status_code
                != 403
            )
    return found


def test_each_route_accepts_only_the_roles_of_the_table(
    make_settings: Callable[..., Settings],
) -> None:
    wanted = {}
    for line in TABLE.strip().splitlines():
        method, path, *roles = line.split()
        wanted[f"{method} {path}"] = "".join(roles)
    # The errors after the role check are normal here.
    with TestClient(create_app(make_settings()), raise_server_exceptions=False) as client:
        assert matrix(client) == wanted


def test_a_staff_role_needs_the_second_factor(make_settings: Callable[..., Settings]) -> None:
    with TestClient(create_app(make_settings()), raise_server_exceptions=False) as client:
        for line in TABLE.strip().splitlines():
            method, path, *_ = line.split()
            if path.startswith("/v1/admin/"):
                token = sign(claims(acc=None, role=None, staff="superadmin", mfa=False))
                url = re.sub(r"{[^}]+}", str(uuid.uuid4()), path)
                answer = client.request(method, url, headers={"authorization": f"Bearer {token}"})
                assert answer.status_code == 403, line
