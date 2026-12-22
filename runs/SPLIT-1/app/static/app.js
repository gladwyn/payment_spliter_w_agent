const $ = (selector) => document.querySelector(selector);
const message = $("#message");
const personForm = $("#person-form");
const expenseForm = $("#expense-form");

const money = (cents) =>
  (Math.abs(cents) / 100).toLocaleString(undefined, { minimumFractionDigits: 2 });

function toCents(text) {
  const match = /^(\d{1,7})(?:\.(\d{1,2}))?$/.exec(text.trim().replaceAll(",", ""));
  if (!match) throw new Error("Enter an amount such as 12.50.");
  return Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
}

async function api(path, method = "GET", body) {
  const response = await fetch(path, { method, body: body && JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function make(tag, text, className = "") {
  const element = document.createElement(tag);
  element.innerHTML = text;
  element.className = className;
  return element;
}

function row(...children) {
  const item = document.createElement("li");
  item.append(...children);
  return item;
}

function showPeople(people) {
  $("#people").replaceChildren(...people.map(({ name, balance_cents: cents }) => {
    const text = cents > 0 ? `is owed ${money(cents)}` : cents < 0 ? `owes ${money(cents)}` : "settled";
    return row(make("span", name), make("span", text, `money ${cents > 0 ? "owed" : cents < 0 ? "owes" : ""}`));
  }));
}

function showChoices(people) {
  const payer = expenseForm.elements.paid_by;
  const chosen = payer.value;
  payer.replaceChildren(...people.map((person) => new Option(person.name, person.id)));
  if (chosen) payer.value = chosen;

  const unticked = new Set([...$("#sharers").querySelectorAll("input:not(:checked)")].map((box) => box.value));
  $("#sharers").replaceChildren(...people.map((person) => {
    const box = Object.assign(document.createElement("input"), { type: "checkbox", value: person.id });
    box.checked = !unticked.has(String(person.id));
    const label = document.createElement("label");
    label.append(box, person.name);
    return label;
  }));
}

function showExpenses(expenses, name) {
  $("#expenses").replaceChildren(...expenses.map((expense) => {
    const text = make("div", expense.description);
    text.append(make("small", `${name(expense.paid_by)} paid, shared by ${expense.shared_by.map(name).join(", ")}`));
    const remove = make("button", "Delete");
    remove.setAttribute("aria-label", `Delete ${expense.description}`);
    remove.onclick = () => attempt(() => api(`/api/expenses/${expense.id}`, "DELETE"));
    return row(text, make("span", money(expense.amount_cents), "money"), remove);
  }));
}

function showPayments({ people, expenses, payments }, name) {
  const empty = !people.length
    ? "Add the people in your group to start."
    : !expenses.length ? "Add a cost to see who owes whom." : "Everyone is settled up.";
  $("#payments").replaceChildren(...(payments.length
    ? payments.map((p) => row(make("span", `${name(p.from)} pays ${name(p.to)}`), make("span", money(p.amount_cents), "money")))
    : [row(make("span", empty))]));
}

async function refresh() {
  const group = await api("/api/group");
  const names = new Map(group.people.map((person) => [person.id, person.name]));
  const name = (id) => names.get(id);
  showPeople(group.people);
  showChoices(group.people);
  showExpenses(group.expenses, name);
  showPayments(group, name);
  $("#costs").hidden = !group.people.length;
}

async function attempt(action) {
  message.textContent = "";
  try {
    await action();
    await refresh();
  } catch (error) {
    message.textContent = error.message;
  }
}

personForm.addEventListener("submit", (event) => {
  event.preventDefault();
  attempt(async () => {
    await api("/api/people", "POST", { name: personForm.elements.name.value });
    personForm.reset();
  });
});

expenseForm.addEventListener("submit", (event) => {
  event.preventDefault();
  attempt(async () => {
    const { description, amount, paid_by: payer } = expenseForm.elements;
    await api("/api/expenses", "POST", {
      description: description.value,
      amount_cents: toCents(amount.value),
      paid_by: Number(payer.value),
      shared_by: [...$("#sharers").querySelectorAll("input:checked")].map((box) => Number(box.value)),
    });
    description.value = amount.value = "";
  });
});

attempt(() => {});
