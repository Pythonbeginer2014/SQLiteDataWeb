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

function updateDbLabel() {
    const checked = Array.from(document.querySelectorAll('input[name="db_name"]:checked'));
    const label = document.getElementById("db_dropdown_label");
    const hidden = document.getElementById("db_names_hidden");
    if (hidden) {
        hidden.value = checked.map((cb) => cb.value).join(",");
    }
    if (checked.length === 0) {
        label.textContent = "Select databases...";
    } else if (checked.length === 1) {
        label.textContent = checked[0].value === "*" ? "* (All Databases)" : checked[0].value;
    } else {
        label.textContent = `${checked.length} databases selected`;
    }
}


document.addEventListener("click", function (e) {
    const dd = document.getElementById("db_dropdown");
    if (dd && dd.open && !dd.contains(e.target)) {
        dd.open = false;
    }
});
