/*
 * Samwab admin sign-in pages (build E32c). Comfort only: every page works without it.
 * - [data-eye]: show or hide a password.
 * - [data-code-boxes]: type the code in one box per digit (paste and phone autofill
 *   fill them all); the real field stays in the form.
 * - [data-password-checks]: the strength bars, the three rules, "Matches".
 * - [data-countdown]: "Send a new code in 0:38", then the button.
 * - [data-carry-email]: "Forgot password?" takes the email already typed.
 */
(function () {
  "use strict";

  document.querySelectorAll("[data-eye]").forEach(function (button) {
    button.addEventListener("click", function () {
      var input = button.parentNode.querySelector("input");
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      button.setAttribute("aria-pressed", String(show));
      button.setAttribute("aria-label", show ? "Hide password" : "Show password");
    });
  });

  document.querySelectorAll("[data-code-boxes]").forEach(function (holder) {
    var real = holder.querySelector("input");
    var count = parseInt(holder.getAttribute("data-length"), 10) || 6;
    if (!real) { return; }
    holder.classList.add("sa-boxed");
    holder.style.setProperty("--n", count);
    real.classList.add("sa-code-real");
    real.setAttribute("tabindex", "-1");
    real.setAttribute("aria-hidden", "true");
    var boxes = [];
    for (var i = 0; i < count; i += 1) {
      var box = document.createElement("input");
      box.type = "text";
      box.className = "sa-box";
      box.inputMode = "numeric";
      box.autocomplete = i === 0 ? "one-time-code" : "off";
      box.maxLength = count; // so a pasted or autofilled code arrives whole
      box.setAttribute("aria-label", "Digit " + (i + 1) + " of " + count);
      holder.appendChild(box);
      boxes.push(box);
    }
    var start = (real.value || "").replace(/\D/g, "");
    boxes.forEach(function (box, index) { box.value = start.charAt(index); });
    function sync() { real.value = boxes.map(function (b) { return b.value; }).join(""); }
    function spread(from, digits) {
      for (var j = 0; j < digits.length && from + j < count; j += 1) { boxes[from + j].value = digits.charAt(j); }
      var next = Math.min(from + digits.length, count - 1);
      boxes[next].focus();
      sync();
      if (real.value.length === count && real.form && real.form.requestSubmit) { real.form.requestSubmit(); }
    }
    boxes.forEach(function (box, index) {
      box.addEventListener("input", function () {
        var digits = box.value.replace(/\D/g, "");
        box.value = "";
        if (digits) { spread(index, digits); } else { sync(); }
      });
      box.addEventListener("keydown", function (event) {
        if (event.key === "Backspace" && !box.value && index > 0) { boxes[index - 1].value = ""; boxes[index - 1].focus(); sync(); event.preventDefault(); }
        if (event.key === "ArrowLeft" && index > 0) { boxes[index - 1].focus(); }
        if (event.key === "ArrowRight" && index < count - 1) { boxes[index + 1].focus(); }
      });
      box.addEventListener("paste", function (event) {
        var text = (event.clipboardData || window.clipboardData).getData("text").replace(/\D/g, "");
        if (text) { event.preventDefault(); spread(0, text); }
      });
    });
    var firstEmpty = boxes.filter(function (b) { return !b.value; })[0] || boxes[0];
    firstEmpty.focus();
  });

  document.querySelectorAll("[data-password-checks]").forEach(function (form) {
    var first = form.querySelector("input[name=password1]");
    var second = form.querySelector("input[name=password2]");
    var meter = form.querySelector(".sa-meter");
    var word = form.querySelector("[data-meter-word]");
    var match = form.querySelector("[data-match]");
    var email = (form.getAttribute("data-email") || "").toLowerCase();
    var local = email.split("@")[0];
    function check() {
      var value = first.value;
      var lower = value.toLowerCase();
      var rules = {
        length: value.length >= 8,
        mix: /[a-z]/i.test(value) && /\d/.test(value),
        email: value.length > 0 && lower !== email && (!local || lower.indexOf(local) === -1)
      };
      var met = 0;
      Object.keys(rules).forEach(function (name) {
        var item = form.querySelector('[data-rule="' + name + '"]');
        if (item) { item.classList.toggle("sa-met", rules[name]); }
        if (rules[name]) { met += 1; }
      });
      var score = value ? met + (met === 3 && value.length >= 12 && /[^a-z0-9]/i.test(value) ? 1 : 0) : 0;
      meter.setAttribute("data-score", String(score));
      word.textContent = ["", "Weak", "Fair", "Good", "Strong"][score];
      if (second.value) {
        var same = second.value === value;
        match.textContent = same ? "Matches" : "Doesn’t match yet";
        match.classList.toggle("sa-ok", same);
      } else { match.textContent = ""; }
    }
    first.addEventListener("input", check);
    second.addEventListener("input", check);
    check();
  });

  document.querySelectorAll("[data-countdown]").forEach(function (holder) {
    var left = parseInt(holder.getAttribute("data-countdown"), 10) || 0;
    var time = holder.querySelector("[data-countdown-time]");
    var button = holder.parentNode.querySelector("[data-countdown-button]");
    var timer = setInterval(function () {
      left -= 1;
      if (left <= 0) {
        clearInterval(timer);
        holder.hidden = true;
        if (button) { button.hidden = false; }
        return;
      }
      time.textContent = "0:" + (left < 10 ? "0" : "") + left;
    }, 1000);
  });

  document.querySelectorAll("[data-carry-email]").forEach(function (link) {
    link.addEventListener("click", function () {
      var field = document.getElementById(link.getAttribute("data-carry-email"));
      if (field && field.value.trim()) {
        link.href = link.getAttribute("href").split("?")[0] + "?email=" + encodeURIComponent(field.value.trim());
      }
    });
  });
})();

/* Build A1: "Copy key" on the two-step set-up page (says "Copied" for 2 seconds). */
(function () {
  "use strict";
  document.querySelectorAll("[data-copy]").forEach(function (button) {
    if (!navigator.clipboard) { button.hidden = true; return; }
    button.addEventListener("click", function () {
      navigator.clipboard.writeText(button.getAttribute("data-copy")).then(function () {
        var label = button.textContent;
        button.textContent = "Copied";
        setTimeout(function () { button.textContent = label; }, 2000);
      });
    });
  });
})();
