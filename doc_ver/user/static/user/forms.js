document.querySelectorAll("form").forEach(form => {
    const first = form.elements.password1 || form.elements.new_password1;
    const second = form.elements.password2 || form.elements.new_password2;
    if (first && second) {
        first.minLength = 8;
        first.pattern = "(?=.*[A-Z])(?=.*[a-z])(?=.*[0-9])(?=.*[^a-zA-Z0-9\\s]).{8,}";
        const confirm = () => second.setCustomValidity(first.value === second.value ? "" : "Passwords must match.");
        first.addEventListener("input", confirm);
        second.addEventListener("input", confirm);
    }
    if (form.elements.mobile) form.elements.mobile.type = "tel";
});
