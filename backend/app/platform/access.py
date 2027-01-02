from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..core.db import check, operator


class Input(BaseModel):
    @field_validator("*")
    @classmethod
    def valid_text(cls, value):
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Invalid text")
        return value

    model_config = ConfigDict(
        extra="forbid", str_max_length=2000, strict=True, str_strip_whitespace=False
    )
    id: int = Field(0, ge=0, lt=2**53)
    target: str = ""
    target_also: str = ""
    match_any: bool = False
    active: bool = False
    area: Literal["module", "docs", "qa", "actions"] = "module"
    level: int = Field(0, ge=0, le=3)
    role: Literal["admin", "member", "viewer"] | None = None
    question: str = ""
    title: str = ""
    description: str = ""
    status: Literal["open", "doing", "done"] = "open"
    assignee: str | None = None
    citation: int | None = Field(None, gt=0, lt=2**53)
    consent: bool = False
    include_context: bool = False


caps = {"owner": 3, "admin": 3, "member": 2, "viewer": 1}


class Access:
    def __init__(self, c, u, o):
        self.c, self.u = c, u
        m = c.execute(
            "select staff.org, role from staff join orgs on org=id where org=%s and person=%s and staff.active and orgs.active for update of orgs",
            (o, u),
        ).fetchone()
        check(m and m["org"])
        self.o = m["org"]
        self.role = m["role"]
        c.execute(
            "select set_config('opsrove.subscription_tenant', %s, true)", (self.o,)
        )
        self.live = bool(
            c.execute(
                """select 1 from subscriptions s join entitlements e using(org,module) join modules m on m.id=s.module join plans p on (p.module,p.id)=(s.module,s.plan)
  where s.org=%s and s.module='knowledge' and s.active and m.active and e.enabled and p.price=0 and s.plan='free'""",
                (self.o,),
            ).fetchone()
        )
        self.levels = {
            r["area"]: min(r["level"], caps[self.role])
            for r in c.execute(
                "select * from permissions where org=%s and person=%s and module='knowledge'",
                (self.o, u),
            )
        }

    def bind_knowledge_tenant(self):
        # The request owns this transaction. The membership lookup supplies the tenant.
        self.c.execute("select set_config('opsrove.tenant_id', %s, true)", (self.o,))

    def require(self, area, n):
        check(
            self.live
            and min(self.levels.get("module", 0), self.levels.get(area, 0)) >= n
        )

    def platform(self, op, b):
        c, o = self.c, self.o
        if op == "state":
            return dict(
                role=self.role,
                levels=self.levels,
                live=self.live,
                subscribed=bool(
                    c.execute(
                        "select 1 from subscriptions where org=%s and module='knowledge'",
                        (o,),
                    ).fetchone()
                ),
            )
        if op == "activate":
            check(self.role == "owner" and b.consent and self.levels.get("module") == 3)
            check(
                c.execute(
                    "select 1 from modules join plans on modules.id=module where module='knowledge' and active and plans.id='free' and price=0"
                ).fetchone()
            )
            c.execute(
                "insert into subscriptions(org,module,plan) values(%s,'knowledge','free') on conflict do nothing",
                (o,),
            )
            check(
                c.execute(
                    "select 1 from subscriptions where org=%s and module='knowledge' and plan='free' and active",
                    (o,),
                ).fetchone()
            )
            c.execute(
                "insert into entitlements(org,module) values(%s,'knowledge') on conflict do nothing",
                (o,),
            )
            return True
        self.require(b.area if op == "grant" else "module", 3)
        check(self.role in ("owner", "admin"))
        if op == "staff":
            return c.execute(
                "select person,role,active,area,level from staff join permissions using(org,person) where org=%s and module='knowledge' order by person,area",
                (o,),
            ).fetchall()
        check(b.target not in (self.u, operator))
        m = c.execute(
            "select role from staff where org=%s and person=%s", (o, b.target)
        ).fetchone()
        check(
            m
            and m["role"] != "owner"
            and (self.role == "owner" or m["role"] != "admin")
        )
        if op == "grant":
            check(b.level <= caps[m["role"]])
            result = c.execute(
                "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s",
                (b.level, o, b.target, b.area),
            )
            # Missing grants must stay missing, not be reported as successful
            # changes or implicitly created by a grant request.
            check(result.rowcount == 1, 409, "Membership permission is unavailable")
        elif op == "membership":
            check(self.role == "owner" and b.role and b.area == "module")
            # Enabling an existing member requires an explicit complete
            # permission matrix. Disabling remains available even when the
            # membership is incomplete; no default grants are created.
            if b.active:
                rows = c.execute(
                    "select area from permissions where org=%s and person=%s and module='knowledge'",
                    (o, b.target),
                ).fetchall()
                check(
                    len(rows) == 4 and {r["area"] for r in rows} == {"module", "docs", "qa", "actions"},
                    409,
                    "Membership permissions are incomplete",
                )
            result = c.execute(
                "update staff set active=%s,role=%s where org=%s and person=%s",
                (b.active, b.role, o, b.target),
            )
            check(result.rowcount == 1, 409, "Membership is unavailable")
            c.execute(
                "update permissions set level=least(level,%s) where org=%s and person=%s",
                (caps[b.role], o, b.target),
            )
        else:
            check(False)
        return True


def _bind_subscription_operator(c, mode, target=""):
    c.execute(
        """select set_config('opsrove.subscription_operator', %s, true),
                  set_config('opsrove.subscription_target', %s, true)""",
        (mode, target),
    )


def control(c, u, op, b):
    check(u == operator)
    if op == "overview":
        _bind_subscription_operator(c, "overview")
        return dict(
            users=c.execute("select * from users order by id").fetchall(),
            orgs=c.execute("select * from orgs order by id").fetchall(),
            modules=c.execute("select * from modules").fetchall(),
            subscriptions=c.execute(
                "select org as id,active from subscriptions where module='knowledge' and plan='free'"
            ).fetchall(),
            audit=c.execute("select * from audit order by at desc limit 30").fetchall(),
        )
    check(op != "users" or b.target != operator)
    queries = {
        "users": "update users set active=%s where id=%s",
        "orgs": "update orgs set active=%s where id=%s",
        "modules": "update modules set active=%s where id=%s",
        "subscriptions": "update subscriptions set active=%s where org=%s and module='knowledge' and plan='free'",
    }
    check(op in queries)
    if op == "subscriptions":
        _bind_subscription_operator(c, "target", b.target)
    check(c.execute(queries[op], (b.active, b.target)).rowcount, 404)
    return True
