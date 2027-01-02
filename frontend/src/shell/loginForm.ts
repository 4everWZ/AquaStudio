import { apiPost } from "@/shared/api/client";
import { errorMessage } from "@/shared/lib/errors";
import styles from "@/shared/styles/workbench.module.css";

/** The first sign-in and the expired-session view use the same form and API. */
export function mountLogin(host: HTMLElement, onAuthenticated: () => Promise<void>, initialError = "") {
  const main = document.createElement("main");
  main.id = "login";
  main.className = styles.loginShell;
  const form = document.createElement("form");
  form.id = "login-form";
  form.className = styles.loginPanel;
  form.method = "post";
  form.innerHTML = `
    <span class="brand-mark ${styles.brandMark}" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none">
        <path
          d="M12 3.2C8.8 7.5 6.5 10.7 6.5 14a5.5 5.5 0 0 0 11 0c0-3.3-2.3-6.5-5.5-10.8Z"
          stroke="currentColor"
          stroke-width="1.9"
          stroke-linejoin="round"
        />
        <path
          d="M9.5 14.5c.3 1.4 1.3 2.3 2.7 2.5"
          stroke="currentColor"
          stroke-width="1.7"
          stroke-linecap="round"
        />
      </svg></span>
    <h1>Aqua Studio</h1>
    <p class="muted">Aqua · Personal Agent</p>
    <label>管理令牌
      <input id="token" type="password" autocomplete="current-password" placeholder="请输入启动令牌..." required>
    </label>
    <p class="hint">使用 Aqua Studio 的管理令牌登录，这个浏览器会保留登录状态。</p>
    <button class="primary" type="submit">登录工作台</button>
    <p id="login-error" role="alert" class="error-text"></p>
  `;
  const input = form.querySelector("input")!;
  const button = form.querySelector("button")!;
  const error = form.querySelector<HTMLElement>("#login-error")!;
  error.textContent = initialError;
  form.onsubmit = async (event) => {
    event.preventDefault();
    const token = input.value.trim();
    if (!token || button.disabled) return;
    input.disabled = button.disabled = true;
    button.setAttribute("aria-busy", "true");
    error.textContent = "";
    try {
      await apiPost("/api/v1/system/auth/login", { body: { token } });
      input.value = "";
      if (typeof localStorage !== "undefined") localStorage.removeItem("tuber_token");
      button.textContent = "正在打开工作台…";
      await onAuthenticated();
    } catch (err) {
      error.textContent = errorMessage(err);
      button.textContent = "登录工作台";
      input.disabled = button.disabled = false;
      button.setAttribute("aria-busy", "false");
    }
  };
  main.append(form);
  host.replaceChildren(main);
  return () => main.remove();
}
