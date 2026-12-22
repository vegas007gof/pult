(() => {
  "use strict";

  const el = (id) => document.getElementById(id);

  const joinView = el("joinView");
  const joinForm = el("joinForm");
  const codeInput = el("codeInput");
  const joinError = el("joinError");
  const remoteView = el("remoteView");
  const statusText = el("statusText");
  const endBtn = el("endBtn");
  const fullscreenBtn = el("fullscreenBtn");
  const stage = el("stage");
  const stageOverlay = el("stageOverlay");
  const overlayTitle = el("overlayTitle");
  const overlayText = el("overlayText");
  const overlayAction = el("overlayAction");
  const spinner = el("spinner");
  const textBar = el("textBar");
  const textInput = el("textInput");
  const sendTextBtn = el("sendTextBtn");
  const canvas = el("screen");
  const ctx = canvas.getContext("2d");

  const SPECIAL_KEYS = new Set([
    "Enter",
    "Backspace",
    "Tab",
    "Escape",
    "Delete",
    "Insert",
    "Home",
    "End",
    "PageUp",
    "PageDown",
    "ArrowUp",
    "ArrowDown",
    "ArrowLeft",
    "ArrowRight",
    "CapsLock",
    "PrintScreen",
    "ScrollLock",
    "Pause",
  ]);

  const MODIFIER_KEYS = new Set(["Control", "Alt", "Shift", "Meta"]);
  const MOUSE_BUTTONS = { 0: "left", 1: "middle", 2: "right" };

  let socket = null;
  let state = "idle";
  let rendering = false;
  let pendingFrame = null;
  let lastMoveSent = 0;
  const pressedButtons = new Set();

  function setStatus(text) {
    statusText.textContent = text;
  }

  function send(payload) {
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    socket.send(JSON.stringify(payload));
  }

  function showOverlay(title, text, showSpinner, showAction) {
    overlayTitle.textContent = title;
    overlayText.textContent = text;
    spinner.hidden = !showSpinner;
    overlayAction.classList.toggle("hidden", !showAction);
    stageOverlay.hidden = false;
  }

  function hideOverlay() {
    stageOverlay.hidden = true;
  }

  function clearCanvas() {
    canvas.removeAttribute("data-ready");
    canvas.width = 0;
    canvas.height = 0;
    if (ctx) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
    pendingFrame = null;
  }

  function hideToolbars() {
    fullscreenBtn.classList.add("hidden");
    endBtn.classList.add("hidden");
    textBar.classList.add("hidden");
  }

  function releaseButtons() {
    if (state === "connected" && socket && socket.readyState === WebSocket.OPEN) {
      for (const button of pressedButtons) {
        send({ type: "mouse_up", button });
      }
    }
    pressedButtons.clear();
  }

  function closeSocket() {
    if (!socket) return;
    const current = socket;
    socket = null;
    current.onopen = null;
    current.onmessage = null;
    current.onerror = null;
    current.onclose = null;
    try {
      current.close();
    } catch (error) {
      // ignore
    }
  }

  function showJoin(message = "") {
    releaseButtons();
    closeSocket();
    state = "idle";
    pendingFrame = null;

    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    }

    joinView.classList.remove("hidden");
    remoteView.classList.add("hidden");
    endBtn.classList.add("hidden");
    fullscreenBtn.classList.add("hidden");
    textBar.classList.add("hidden");
    stageOverlay.hidden = true;
    joinError.textContent = message;
    clearCanvas();
    setStatus("Введите код для подключения");

    window.setTimeout(() => codeInput.focus(), 0);
  }

  function connect(code) {
    releaseButtons();
    closeSocket();

    joinError.textContent = "";
    joinView.classList.add("hidden");
    remoteView.classList.remove("hidden");
    endBtn.classList.remove("hidden");
    endBtn.textContent = "Отменить";
    fullscreenBtn.classList.add("hidden");
    textBar.classList.add("hidden");
    state = "joining";
    setStatus("Подключение…");
    clearCanvas();
    showOverlay("Подключаемся", "Проверяем код сессии…", true, false);

    const protocol = window.location.protocol === "https:" ? "wss://" : "ws://";
    const ws = new WebSocket(`${protocol}${window.location.host}/ws/viewer`);
    socket = ws;
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      if (socket === ws) {
        ws.send(JSON.stringify({ type: "join", code }));
      }
    };

    ws.onmessage = (event) => {
      if (socket !== ws) return;
      if (typeof event.data === "string") {
        let data;
        try {
          data = JSON.parse(event.data);
        } catch (error) {
          return;
        }
        handleData(data);
      } else if (event.data instanceof ArrayBuffer) {
        handleFrame(event.data);
      } else if (event.data instanceof Blob) {
        event.data.arrayBuffer().then(handleFrame).catch(() => {});
      }
    };

    ws.onerror = () => {
      if (socket === ws) {
        setStatus("Ошибка соединения");
      }
    };

    ws.onclose = () => {
      if (socket === ws) {
        socket = null;
        handleSocketClosed();
      }
    };
  }

  function handleSocketClosed() {
    if (state === "connected") {
      state = "ended";
      releaseButtons();
      hideToolbars();
      showOverlay(
        "Связь потеряна",
        "Сеанс завершён или соединение оборвалось.",
        false,
        true,
      );
      setStatus("Связь потеряна");
    } else if (state === "joining" || state === "waiting") {
      showJoin("Не удалось подключиться. Проверьте код и попробуйте снова.");
    }
  }

  function handleData(data) {
    const kind = data.type;

    if (kind === "waiting") {
      state = "waiting";
      endBtn.textContent = "Отменить";
      setStatus("Ожидаем подтверждения…");
      showOverlay(
        "Ожидаем подтверждения",
        "Пользователь должен разрешить подключение в окне Pult Agent.",
        true,
        false,
      );
      return;
    }

    if (kind === "approved") {
      state = "connected";
      endBtn.textContent = "Завершить";
      fullscreenBtn.classList.remove("hidden");
      textBar.classList.remove("hidden");
      setStatus("Подключено");
      showOverlay("Подключено", "Получаем изображение…", true, false);
      return;
    }

    if (kind === "screen_info") {
      if (data.width && data.height) {
        setStatus(`Подключено · ${data.width}×${data.height}`);
      }
      return;
    }

    if (kind === "denied") {
      state = "ended";
      releaseButtons();
      closeSocket();
      hideToolbars();
      setStatus("Подключение не разрешено");
      showOverlay(
        "Подключение не разрешено",
        data.message || "Пользователь отклонил запрос.",
        false,
        true,
      );
      return;
    }

    if (kind === "error") {
      if (state === "joining" || state === "waiting") {
        showJoin(data.message || "Сессия не найдена");
      } else {
        state = "ended";
        releaseButtons();
        closeSocket();
        hideToolbars();
        setStatus("Ошибка подключения");
        showOverlay("Ошибка", data.message || "Не удалось подключиться.", false, true);
      }
      return;
    }

    if (kind === "agent_left" || kind === "ended") {
      state = "ended";
      releaseButtons();
      closeSocket();
      hideToolbars();
      setStatus("Сеанс завершён");
      showOverlay(
        "Сеанс завершён",
        "Пользователь закрыл агент или завершил сеанс.",
        false,
        true,
      );
    }
  }

  function loadImage(buffer) {
    return new Promise((resolve, reject) => {
      const blob = new Blob([buffer], { type: "image/jpeg" });
      const url = URL.createObjectURL(blob);
      const image = new Image();
      image.onload = () => {
        URL.revokeObjectURL(url);
        resolve(image);
      };
      image.onerror = (error) => {
        URL.revokeObjectURL(url);
        reject(error);
      };
      image.src = url;
    });
  }

  async function renderFrame(buffer) {
    if (state !== "connected") return;

    let image;
    if (window.createImageBitmap) {
      const blob = new Blob([buffer], { type: "image/jpeg" });
      image = await window.createImageBitmap(blob);
    } else {
      image = await loadImage(buffer);
    }

    if (state !== "connected") {
      if (image.close) image.close();
      return;
    }

    const width = image.width || image.naturalWidth;
    const height = image.height || image.naturalHeight;

    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }

    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(image, 0, 0);

    if (image.close) image.close();

    if (canvas.dataset.ready !== "1") {
      canvas.dataset.ready = "1";
      hideOverlay();
      canvas.focus({ preventScroll: true });
    }
  }

  function handleFrame(buffer) {
    if (state !== "connected") return;
    if (rendering) {
      pendingFrame = buffer;
      return;
    }

    rendering = true;
    renderFrame(buffer)
      .catch(() => {})
      .finally(() => {
        rendering = false;
        if (pendingFrame) {
          const next = pendingFrame;
          pendingFrame = null;
          handleFrame(next);
        }
      });
  }

  function normalizedPoint(event) {
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    return {
      x: Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width)),
      y: Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height)),
    };
  }

  function handleMouseDown(event) {
    if (state !== "connected") return;
    const button = MOUSE_BUTTONS[event.button];
    if (!button) return;
    event.preventDefault();
    canvas.focus({ preventScroll: true });
    const point = normalizedPoint(event);
    if (!point) return;
    send({ type: "mouse_move", x: point.x, y: point.y });
    send({ type: "mouse_down", button });
    pressedButtons.add(button);
  }

  function handleMouseMove(event) {
    if (state !== "connected") return;
    const now = performance.now();
    if (now - lastMoveSent < 28) return;
    const point = normalizedPoint(event);
    if (!point) return;
    lastMoveSent = now;
    send({ type: "mouse_move", x: point.x, y: point.y });
  }

  function handleMouseUp(event) {
    if (state !== "connected") return;
    const button = MOUSE_BUTTONS[event.button];
    if (!button) return;
    pressedButtons.delete(button);
    send({ type: "mouse_up", button });
  }

  function handleWheel(event) {
    if (state !== "connected") return;
    event.preventDefault();
    if (!event.deltaY) return;
    const steps =
      -Math.sign(event.deltaY) *
      Math.max(1, Math.min(10, Math.round(Math.abs(event.deltaY) / 100)));
    send({ type: "mouse_wheel", delta: steps });
  }

  function handleKeyDown(event) {
    if (state !== "connected") return;
    if (document.activeElement !== canvas) return;
    if (event.isComposing) return;

    const key = event.key;
    if (!key) return;

    if (MODIFIER_KEYS.has(key)) {
      event.preventDefault();
      return;
    }

    if (key === "Escape" && document.fullscreenElement) {
      return;
    }

    if (key === "Unidentified" || key === "Dead" || key === "Process") {
      return;
    }

    const modifiers = [];
    if (event.ctrlKey) modifiers.push("ctrl");
    if (event.altKey) modifiers.push("alt");
    if (event.shiftKey) modifiers.push("shift");
    if (event.metaKey) modifiers.push("meta");

    if (
      modifiers.includes("ctrl") ||
      modifiers.includes("alt") ||
      modifiers.includes("meta")
    ) {
      event.preventDefault();
      send({ type: "combo", key, modifiers });
      return;
    }

    if (key.length === 1) {
      event.preventDefault();
      send({ type: "text", text: key });
      return;
    }

    if (SPECIAL_KEYS.has(key) || /^F\d{1,2}$/.test(key)) {
      event.preventDefault();
      if (modifiers.length) {
        send({ type: "combo", key, modifiers });
      } else {
        send({ type: "key", key });
      }
    }
  }

  function sendText() {
    if (state !== "connected") return;
    const text = textInput.value;
    if (!text) return;
    send({ type: "text", text });
    textInput.value = "";
    canvas.focus({ preventScroll: true });
  }

  async function toggleFullscreen() {
    try {
      if (!document.fullscreenElement) {
        await remoteView.requestFullscreen();
        canvas.focus({ preventScroll: true });
      } else {
        await document.exitFullscreen();
      }
    } catch (error) {
      setStatus("Полноэкранный режим недоступен");
    }
  }

  joinForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const code = codeInput.value.trim().toUpperCase();
    if (!/^[A-Z0-9]{6}$/.test(code)) {
      joinError.textContent = "Код состоит из 6 букв и цифр";
      codeInput.focus();
      return;
    }
    connect(code);
  });

  codeInput.addEventListener("input", () => {
    const cleaned = codeInput.value
      .toUpperCase()
      .replace(/[^A-Z0-9]/g, "")
      .slice(0, 6);
    if (codeInput.value !== cleaned) {
      codeInput.value = cleaned;
    }
  });

  endBtn.addEventListener("click", () => {
    if (state === "connected") {
      send({ type: "end_session" });
      releaseButtons();
      closeSocket();
      state = "ended";
      hideToolbars();
      setStatus("Сеанс завершён");
      showOverlay("Сеанс завершён", "Вы завершили подключение.", false, true);
      return;
    }

    if (state === "joining" || state === "waiting") {
      send({ type: "cancel" });
      showJoin();
      return;
    }

    showJoin();
  });

  overlayAction.addEventListener("click", () => {
    showJoin();
  });

  fullscreenBtn.addEventListener("click", toggleFullscreen);

  document.addEventListener("fullscreenchange", () => {
    fullscreenBtn.textContent = document.fullscreenElement
      ? "Выйти из полного экрана"
      : "Во весь экран";
    if (document.fullscreenElement) {
      canvas.focus({ preventScroll: true });
    }
  });

  canvas.addEventListener("mousedown", handleMouseDown);
  canvas.addEventListener("mousemove", handleMouseMove);
  canvas.addEventListener("wheel", handleWheel, { passive: false });
  canvas.addEventListener("contextmenu", (event) => event.preventDefault());

  window.addEventListener("mouseup", handleMouseUp);
  window.addEventListener("blur", releaseButtons);
  window.addEventListener("keydown", handleKeyDown);

  textInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      sendText();
    }
  });

  sendTextBtn.addEventListener("click", sendText);

  window.addEventListener("pagehide", () => {
    releaseButtons();
    closeSocket();
  });

  const initialCode = (new URLSearchParams(window.location.search).get("code") || "")
    .trim()
    .toUpperCase();

  if (/^[A-Z0-9]{6}$/.test(initialCode)) {
    codeInput.value = initialCode;
    connect(initialCode);
  } else {
    showJoin();
  }
})();
