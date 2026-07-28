const MESSAGES = {
  bad: "That password is not right.",
  throttled: "Too many attempts. Wait a few minutes and try again.",
};

const reason = new URLSearchParams(window.location.search).get("error");
const alert = document.getElementById("alert");
if (reason && MESSAGES[reason]) {
  alert.textContent = MESSAGES[reason];
  alert.hidden = false;
}
