const manage = document.querySelector('#manage');
const panel = document.querySelector('#management');
const verification = document.querySelector('#verification');
const form = document.querySelector('#subscription');
const picker = document.querySelector('#subscriptions');
const account = document.querySelector('#account');
const status = document.querySelector('#status');
const signOut = document.querySelector('#sign-out');
const previous = document.querySelector('#previous');
const next = document.querySelector('#next');
const save = form.querySelector('[value="PUT"]');
const remove = form.querySelector('[value="DELETE"]');
const pageSize = 50;
let signInToken = new URLSearchParams(location.hash.slice(1)).get('sign-in');
let subscriptions = [];
let offset = 0;

if (signInToken !== null) history.replaceState(null, '', location.pathname + location.search);

async function request(path, method = 'GET', body) {
  const options = {method};
  if (body) {
    options.headers = {'Content-Type': 'application/json'};
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (response.status === 204 || response.status === 202) return;
  const data = await response.json().catch(() => null);
  if (response.ok) return data;
  const detail = typeof data?.detail === 'string' ? data.detail : 'Check your input and try again.';
  const error = new Error(detail);
  error.status = response.status;
  throw error;
}

function selectSubscription() {
  const selected = subscriptions[picker.value];
  form.elements.ticker.value = selected?.ticker ?? '';
  form.elements.username.value = selected?.username ?? '';
  save.disabled = remove.disabled = !selected;
}

async function loadSubscriptions() {
  subscriptions = await request(`/manage/subscription?limit=${pageSize}&offset=${offset}`);
  if (!subscriptions.length && offset) {
    offset -= pageSize;
    return loadSubscriptions();
  }
  picker.replaceChildren(new Option('New subscription', ''));
  subscriptions.forEach((row, index) => picker.add(new Option(`${row.ticker} · ${row.username}`, index)));
  previous.hidden = offset === 0;
  next.hidden = subscriptions.length < pageSize;
  selectSubscription();
}

function showVerification() {
  form.hidden = true;
  form.reset();
  picker.replaceChildren();
  account.textContent = '';
  subscriptions = [];
  offset = 0;
  verification.hidden = false;
  verification.elements.email.focus();
}

function showError(error) {
  if (error.status === 401) showVerification();
  status.textContent = error.message;
}

manage.addEventListener('click', async () => {
  panel.hidden = !panel.hidden;
  manage.setAttribute('aria-expanded', String(!panel.hidden));
  status.textContent = '';
  if (panel.hidden) return;
  manage.disabled = true;
  verification.hidden = form.hidden = true;
  try {
    if (signInToken) {
      const token = signInToken;
      signInToken = null;
      await request('/manage/session', 'POST', {token});
    }
    const session = await request('/manage/session');
    account.textContent = session.email;
    await loadSubscriptions();
    form.hidden = false;
  } catch (error) {
    showVerification();
    if (error.status !== 401 || error.message !== 'Verify your email to continue.') showError(error);
  } finally {
    manage.disabled = false;
  }
});

verification.addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = verification.querySelector('button');
  button.disabled = true;
  try {
    await request('/manage/email', 'POST', {email: verification.elements.email.value.trim()});
    status.textContent = 'Check your inbox for a verification link.';
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
  }
});

picker.addEventListener('change', selectSubscription);
for (const [button, step] of [[previous, -pageSize], [next, pageSize]]) {
  button.addEventListener('click', async () => {
    const oldOffset = offset;
    offset += step;
    button.disabled = true;
    try {
      await loadSubscriptions();
    } catch (error) {
      offset = oldOffset;
      showError(error);
    } finally {
      button.disabled = false;
    }
  });
}

signOut.addEventListener('click', async () => {
  signOut.disabled = true;
  try {
    await request('/manage/session', 'DELETE');
    showVerification();
    status.textContent = 'Signed out.';
  } catch (error) {
    showError(error);
  } finally {
    signOut.disabled = false;
  }
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const method = event.submitter?.value ?? 'POST';
  const selected = subscriptions[picker.value];
  if (method !== 'POST' && !selected) return;
  if (method !== 'DELETE' && !form.reportValidity()) return;
  if (method === 'DELETE' && !window.confirm(`Delete the ${selected.ticker} subscription?`)) return;
  const body = method === 'DELETE' ? undefined : {
    ticker: form.elements.ticker.value.trim().toUpperCase(),
    username: form.elements.username.value,
  };
  const target = method === 'POST' ? '' : `?${new URLSearchParams({userid: selected.userid, ticker: selected.ticker})}`;
  const buttons = [...form.querySelectorAll('button')];
  const wasDisabled = buttons.map((button) => button.disabled);
  buttons.forEach((button) => { button.disabled = true; });
  try {
    await request(`/manage/subscription${target}`, method, body);
    await loadSubscriptions();
    status.textContent = {POST: 'Subscription added.', PUT: 'Subscription saved.', DELETE: 'Subscription deleted.'}[method];
  } catch (error) {
    showError(error);
  } finally {
    buttons.forEach((button, index) => { button.disabled = wasDisabled[index]; });
    save.disabled = remove.disabled = !subscriptions[picker.value];
  }
});
