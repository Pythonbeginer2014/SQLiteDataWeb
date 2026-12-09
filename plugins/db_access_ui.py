from functools import wraps
from http.cookies import SimpleCookie

from datasette import Response, hookimpl

from plugins.db_loader_acl import check_admin, hash_password, sync_databases, verify_password


def get_actor_from_scope(datasette, scope):
    if scope.get("actor"):
        return scope["actor"]
    headers = dict(scope.get("headers") or [])
    cookie_header = headers.get(b"cookie", b"").decode("latin-1")
    if not cookie_header:
        return None
    cookies = SimpleCookie()
    cookies.load(cookie_header)
    if "ds_actor" not in cookies:
        return None
    try:
        decoded = datasette.unsign(cookies["ds_actor"].value, "actor")
        return decoded.get("a") if isinstance(decoded, dict) else None
    except Exception:
        return None


@hookimpl
def asgi_wrapper(datasette):
    def wrap_with_login_redirect(app):
        @wraps(app)
        async def add_login_redirect(scope, receive, send):
            if scope["type"] == "http":
                path = scope.get("path", "")
                actor = get_actor_from_scope(datasette, scope)
                login_path = datasette.urls.path("/-/dyn-login")

                if (
                        not actor
                        and not path.startswith("/-/static")
                        and path not in (login_path, datasette.urls.path("/-/logout"))
                ):
                    response = Response.redirect(login_path)
                    await response.asgi_send(send)
                    return

            await app(scope, receive, send)

        return add_login_redirect

    return wrap_with_login_redirect


@hookimpl
def menu_links(datasette, actor):
    async def inner():
        if not actor:
            return [
                {
                    "href": datasette.urls.path("/-/dyn-login"),
                    "label": "User Login",
                }
            ]
        links = [
            {
                "href": datasette.urls.path("/-/change-password"),
                "label": "Change Password",
            }
        ]
        if await check_admin(datasette, actor):
            links.insert(
                0,
                {
                    "href": datasette.urls.path("/-/access-control"),
                    "label": "Database Access Control",
                },
            )
        return links

    return inner


async def dyn_logout_view(scope, receive, datasette, request):
    response = Response.redirect(datasette.urls.path("/-/dyn-login"))
    response.set_cookie("ds_actor", "", max_age=0)
    return response


@hookimpl
def extra_body_script():
    return """
    document.querySelectorAll('form[action$="/-/logout"]').forEach(f => {
        f.addEventListener('submit', function(e) {
            e.preventDefault();
            window.location.href = f.action;
        });
    });
    """


@hookimpl
def register_routes():
    return [
        (r"^/-/access-control$", access_control_view),
        (r"^/-/dyn-login$", dyn_login_view),
        (r"^/-/change-password$", change_password_view),
        (r"^/-/logout$", dyn_logout_view),
    ]


async def dyn_login_view(scope, receive, datasette, request):
    error = ""
    if request.method == "POST":
        form = await request.post_vars()
        user_id = form.get("user_id", "").strip()
        password = form.get("password", "")

        internal_db = datasette.get_internal_database()
        res = await internal_db.execute(
            "SELECT password_hash FROM dyn_users WHERE user_id = ?", [user_id]
        )
        row = res.first()
        if row and verify_password(password, row[0]):
            response = Response.redirect(datasette.urls.path("/"))
            response.set_cookie(
                "ds_actor",
                datasette.sign({"a": {"id": user_id}}, "actor"),
            )
            return response
        error = "Invalid User ID or password."

    return Response.html(
        await datasette.render_template(
            "dyn_login.html",
            {"error": error},
            request=request,
        )
    )


async def change_password_view(scope, receive, datasette, request):
    if not request.actor or not request.actor.get("id"):
        return Response.redirect(datasette.urls.path("/-/dyn-login"))

    user_id = request.actor["id"]
    internal_db = datasette.get_internal_database()
    error = ""
    message = ""

    if request.method == "POST":
        form = await request.post_vars()
        current_password = form.get("current_password", "")
        new_password = form.get("new_password", "")
        confirm_password = form.get("confirm_password", "")

        res = await internal_db.execute(
            "SELECT password_hash FROM dyn_users WHERE user_id = ?", [user_id]
        )
        row = res.first()

        if not row:
            error = "Password management is not enabled for this external account."
        elif not verify_password(current_password, row[0]):
            error = "Current password is incorrect."
        elif len(new_password) < 4:
            error = "New password must be at least 4 characters long."
        elif new_password != confirm_password:
            error = "New password and confirmation do not match."
        else:
            await internal_db.execute_write(
                "UPDATE dyn_users SET password_hash = ? WHERE user_id = ?",
                [hash_password(new_password), user_id],
            )
            message = "Password updated successfully."

    return Response.html(
        await datasette.render_template(
            "change_password.html",
            {
                "user_id": user_id,
                "error": error,
                "message": message,
            },
            request=request,
        )
    )


async def access_control_view(scope, receive, datasette, request):
    if not await check_admin(datasette, request.actor):
        return Response.html(
            "<h1>403 Forbidden</h1><p>Admin access required.</p>",
            status=403,
        )

    if not getattr(datasette, "_db_categories", None):
        sync_databases(datasette)

    internal_db = datasette.get_internal_database()
    db_categories = getattr(datasette, "_db_categories", {})
    active_tab = request.args.get("tab", "roles")
    if active_tab not in ("roles", "users", "access"):
        active_tab = "roles"
    message = ""

    if request.method == "POST":
        form = await request.post_vars()
        op = form.get("op")

        if op == "add_role":
            role_name = form.get("role_name", "").strip()
            description = form.get("description", "").strip()
            if role_name:
                await internal_db.execute_write(
                    """
                    INSERT INTO dyn_roles (role_name, description)
                    VALUES (?, ?)
                    ON CONFLICT(role_name) DO UPDATE SET description = excluded.description
                    """,
                    [role_name, description],
                )
                return Response.redirect(
                    datasette.urls.path("/-/access-control?tab=roles&msg=Role+saved")
                )
            message = "Please enter a role name."
            active_tab = "roles"

        elif op == "delete_role":
            role_name = form.get("role_name", "").strip()
            if role_name:
                await internal_db.execute_write(
                    "DELETE FROM dyn_roles WHERE role_name = ?", [role_name]
                )
                await internal_db.execute_write(
                    "DELETE FROM dyn_user_roles WHERE role_name = ?", [role_name]
                )
                await internal_db.execute_write(
                    "DELETE FROM dyn_db_acl WHERE subject_type = 'role' AND subject_value = ?",
                    [role_name],
                )
                return Response.redirect(
                    datasette.urls.path("/-/access-control?tab=roles&msg=Role+deleted")
                )


        elif op == "assign_user_role":

            user_id = form.get("user_id", "").strip()

            default_password = form.get("default_password", "").strip()

            raw_roles = form.get("role_names", "")

            role_names = [r.strip() for r in raw_roles.split(",") if r.strip()]

            if user_id and role_names:

                if default_password:
                    pw_hash = hash_password(default_password)

                    await internal_db.execute_write(

                        """

                        INSERT INTO dyn_users (user_id, password_hash)

                        VALUES (?, ?)

                        ON CONFLICT(user_id) DO UPDATE SET password_hash = excluded.password_hash

                        """,

                        [user_id, pw_hash],

                    )

                for role_name in role_names:
                    await internal_db.execute_write(

                        """

                        INSERT OR IGNORE INTO dyn_user_roles (user_id, role_name)

                        VALUES (?, ?)

                        """,

                        [user_id, role_name],

                    )

                count = len(role_names)

                return Response.redirect(

                    datasette.urls.path(

                        f"/-/access-control?tab=users&msg=User+assigned+to+{count}+role(s)"

                    )

                )

            message = "Please enter a User ID and select at least one Role."

            active_tab = "users"


        elif op == "remove_user_role":
            assign_id = form.get("assign_id")
            if assign_id:
                await internal_db.execute_write(
                    "DELETE FROM dyn_user_roles WHERE id = ?", [assign_id]
                )
                return Response.redirect(
                    datasette.urls.path(
                        "/-/access-control?tab=users&msg=User+removed+from+role"
                    )
                )

        elif op == "add_acl":
            raw_dbs = form.get("db_names", "")
            db_names = [d.strip() for d in raw_dbs.split(",") if d.strip()]

            subject_type = form.get("subject_type", "role").strip()
            subject_value = (
                form.get("role_select", "").strip()
                if subject_type == "role"
                else form.get("user_input", "").strip()
            )
            allow_sql = 1 if form.get("allow_sql") == "1" else 0

            if subject_value and db_names:
                for db_name in db_names:
                    await internal_db.execute_write(
                        """
                        INSERT INTO dyn_db_acl (subject_type, subject_value, db_name, allow_sql)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(subject_type, subject_value, db_name)
                        DO UPDATE SET allow_sql = excluded.allow_sql
                        """,
                        [subject_type, subject_value, db_name, allow_sql],
                    )
                count = len(db_names)
                return Response.redirect(
                    datasette.urls.path(
                        f"/-/access-control?tab=access&msg=Saved+access+for+{count}+database(s)"
                    )
                )
            message = "Please select a Role (or enter a User ID) and at least one database."
            active_tab = "access"

        elif op == "delete_acl":
            rule_id = form.get("rule_id")
            if rule_id:
                await internal_db.execute_write(
                    "DELETE FROM dyn_db_acl WHERE id = ?", [rule_id]
                )
                return Response.redirect(
                    datasette.urls.path(
                        "/-/access-control?tab=access&msg=Access+rule+revoked"
                    )
                )

    if not message and request.args.get("msg"):
        message = request.args.get("msg")

    roles_res = await internal_db.execute(
        "SELECT role_name, description FROM dyn_roles ORDER BY role_name"
    )
    user_roles_res = await internal_db.execute(
        """
        SELECT ur.id, ur.user_id, ur.role_name, (u.user_id IS NOT NULL) AS has_pw
        FROM dyn_user_roles ur
        LEFT JOIN dyn_users u ON ur.user_id = u.user_id
        ORDER BY ur.role_name, ur.user_id
        """
    )
    acl_res = await internal_db.execute(
        """
        SELECT id, subject_type, subject_value, db_name, allow_sql
        FROM dyn_db_acl
        ORDER BY db_name, subject_type, subject_value
        """
    )

    all_dbs = []
    for db_name in sorted(datasette.databases.keys()):
        if db_name in ("_internal", "_memory"):
            continue
        info = db_categories.get(
            db_name, {"category": "General", "short_name": db_name}
        )
        all_dbs.append((db_name, info))

    sorted_dbs = sorted(
        all_dbs,
        key=lambda item: (item[1]["category"], item[1]["short_name"]),
    )

    roles = [{"name": r[0], "description": r[1]} for r in roles_res.rows]
    user_roles = [
        {"id": r[0], "user_id": r[1], "role_name": r[2], "has_pw": bool(r[3])}
        for r in user_roles_res.rows
    ]
    rules = [
        {
            "id": r[0],
            "subject_type": r[1],
            "subject_value": r[2],
            "db_name": r[3],
            "allow_sql": bool(r[4]),
            "cat_info": db_categories.get(r[3]),
        }
        for r in acl_res.rows
    ]

    return Response.html(
        await datasette.render_template(
            "access_control.html",
            {
                "active_tab": active_tab,
                "message": message,
                "roles": roles,
                "user_roles": user_roles,
                "sorted_dbs": sorted_dbs,
                "rules": rules,
            },
            request=request,
        )
    )
