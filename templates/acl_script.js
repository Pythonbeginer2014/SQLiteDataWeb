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
