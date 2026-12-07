(self.webpackChunk_N_E = self.webpackChunk_N_E || []).push([[17], {}]);
async function showBooks() {
  const headers = {};
  const session = window.sessionStorage.getItem("reader-session");
  if (session) headers.Authorization = "Bearer " + session;
  const response = await fetch("/api/books", { headers });
  if (!response.ok) return;
  const list = document.querySelector("#new-books");
  const catalog = await response.json();
  for (const book of catalog.items) {
    const row = document.createElement("li");
    row.textContent = book.title;
    list.appendChild(row);
  }
}
showBooks();
