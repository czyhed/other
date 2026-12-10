const login = document.getElementById('login');
const detail = document.getElementById('detail');

window.employeeLogin.notice().then(message => {
  if (message) detail.textContent = message;
  login.disabled = false;
});
login.addEventListener('click', () => {
  login.disabled = true;
  window.employeeLogin.start();
});
