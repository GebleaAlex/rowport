// Development page only (index.html). Start a demo server first:
//   rowport serve --demo --schema examples/customers.schema.json --port 8787
import "./element";

const api = (import.meta.env.VITE_ROWPORT_API as string | undefined) ?? "http://127.0.0.1:8787";
const params = new URLSearchParams(location.search);
const importer = document.getElementById("importer");

async function start(): Promise<void> {
  const response = await fetch(`${api}/v1/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ schema_name: params.get("schema") ?? "customers" }),
  });
  const session = (await response.json()) as { id: string; token: string };
  importer?.setAttribute("api-url", api);
  importer?.setAttribute("token", session.token);
  importer?.setAttribute("locale", params.get("locale") ?? "en");
  importer?.setAttribute("theme", params.get("theme") ?? "auto");
  importer?.setAttribute("session-id", session.id);
}

importer?.addEventListener("rowport:complete", (event) => console.log("rowport:complete", (event as CustomEvent).detail));
importer?.addEventListener("rowport:cancel", () => void start());
void start();
