function toggleSubjectInput() {
    const type = document.getElementById("subject_type").value;
    const roleSelect = document.getElementById("role_select");
    const userInput = document.getElementById("user_input");
    const label = document.getElementById("subject_label");
    if (type === "role") {
        roleSelect.style.display = "block";
        userInput.style.display = "none";
        label.textContent = "Select Role";
    } else {
        roleSelect.style.display = "none";
        userInput.style.display = "block";
        label.textContent = "User ID";
    }
}

function updateRoleLabel() {
    const checked = Array.from(document.querySelectorAll('input[name="role_select_cb"]:checked'));
    const label = document.getElementById("role_dropdown_label");
    const hidden = document.getElementById("role_names_hidden");
    if (hidden) {
        hidden.value = checked.map((cb) => cb.value).join(",");
    }
    if (!label) return;
    if (checked.length === 0) {
        label.textContent = "Select roles...";
    } else if (checked.length === 1) {
        label.textContent = checked[0].value;
    } else {
        label.textContent = `${checked.length} roles selected`;
    }
}

function updateDbLabel() {
    const checked = Array.from(document.querySelectorAll('input[name="db_name"]:checked'));
    const label = document.getElementById("db_dropdown_label");
    const hidden = document.getElementById("db_names_hidden");
    if (hidden) {
        hidden.value = checked.map((cb) => cb.value).join(",");
    }
    if (!label) return;
    if (checked.length === 0) {
        label.textContent = "Select databases...";
    } else if (checked.length === 1) {
        label.textContent = checked[0].value === "*" ? "* (All Databases)" : checked[0].value;
    } else {
        label.textContent = `${checked.length} databases selected`;
    }
}

document.addEventListener("click", function (e) {
    ["db_dropdown", "role_dropdown"].forEach((id) => {
        const dd = document.getElementById(id);
        if (dd && dd.open && !dd.contains(e.target)) {
            dd.open = false;
        }
    });
});

document.addEventListener("DOMContentLoaded", function () {
    const PAGE_SIZE = 15;

    document.querySelectorAll(".acl-card table").forEach((table) => {
        const tbody = table.querySelector("tbody");
        if (!tbody) return;

        const rows = Array.from(tbody.querySelectorAll("tr")).filter(
            (r) => !r.querySelector("td[colspan]")
        );
        if (rows.length <= PAGE_SIZE) return;

        let currentPage = 1;
        const totalPages = Math.ceil(rows.length / PAGE_SIZE);

        const pager = document.createElement("div");
        pager.className = "acl-pager";

        const info = document.createElement("span");
        const btns = document.createElement("div");
        btns.className = "acl-pager-btns";

        const prevBtn = document.createElement("button");
        prevBtn.type = "button";
        prevBtn.textContent = "← Previous";

        const nextBtn = document.createElement("button");
        nextBtn.type = "button";
        nextBtn.textContent = "Next →";

        btns.appendChild(prevBtn);
        btns.appendChild(nextBtn);
        pager.appendChild(info);
        pager.appendChild(btns);
        table.parentNode.insertBefore(pager, table.nextSibling);

        function renderPage(page) {
            currentPage = Math.max(1, Math.min(page, totalPages));
            const start = (currentPage - 1) * PAGE_SIZE;
            const end = start + PAGE_SIZE;

            rows.forEach((row, idx) => {
                row.style.display = idx >= start && idx < end ? "" : "none";
            });

            info.textContent = `Showing ${start + 1}–${Math.min(end, rows.length)} of ${rows.length} (Page ${currentPage} of ${totalPages})`;
            prevBtn.disabled = currentPage === 1;
            nextBtn.disabled = currentPage === totalPages;
        }

        prevBtn.addEventListener("click", () => renderPage(currentPage - 1));
        nextBtn.addEventListener("click", () => renderPage(currentPage + 1));

        renderPage(1);
    });
});
