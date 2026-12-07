const app = document.querySelector("#app");
app.dataset.base = import.meta.env?.BASE_URL ?? "/";
const xhr = new XMLHttpRequest();
xhr.open("GET", "/api/events?period=week");
xhr.responseType = "json";
xhr.onload = () => {
  if (xhr.status === 200 && Array.isArray(xhr.response)) {
    app.dataset.count = String(xhr.response.length);
  }
};
xhr.send();
