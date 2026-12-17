(function () {
  const LANGS = ["ar", "en", "fr", "de", "tr", "ru", "es"];
  const SESSION_KEY = "between_us.session";
  const LANG_KEY = "between_us.lang";

  const state = {
    lang: localStorage.getItem(LANG_KEY) || detectLang(),
    me: null,
    token: null,
    room: null,
    answered: false,
    timerToken: null,
  };

  const el = (id) => document.getElementById(id);
  const socket = io({
    path: "/socket.io",
    transports: ["websocket", "polling"],
    reconnection: true,
    reconnectionDelay: 700,
    reconnectionAttempts: Infinity,
  });

  function detectLang() {
    const nav = (navigator.language || "en").slice(0, 2).toLowerCase();
    return LANGS.includes(nav) ? nav : "en";
  }

  function tx(key, vars) {
    return t(state.lang, key, vars);
  }

  function applyI18n() {
    const table = I18N[state.lang] || I18N.en;
    document.documentElement.lang = state.lang;
    document.documentElement.dir = table.dir;
    document.title = tx("appTitle");
    document.querySelectorAll("[data-i18n]").forEach((node) => {
      node.textContent = tx(node.getAttribute("data-i18n"));
    });
    el("playerName").placeholder = tx("namePlaceholder");
    el("roomCode").placeholder = tx("roomCodePlaceholder");
    el("questionText").placeholder = tx("questionPlaceholder");
    el("answerText").placeholder = tx("answerPlaceholder");
    el("scoresBtn").setAttribute("aria-label", tx("scores"));
    el("exitBtn").setAttribute("aria-label", tx("exit"));
    renderLangGrid();
  }

  function renderLangGrid() {
    const grid = el("langGrid");
    grid.innerHTML = "";
    LANGS.forEach((code) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "lang-btn" + (code === state.lang ? " active" : "");
      btn.textContent = I18N[code].name;
      btn.addEventListener("click", () => {
        state.lang = code;
        localStorage.setItem(LANG_KEY, code);
        applyI18n();
        if (state.room) renderRoom(state.room);
      });
      grid.appendChild(btn);
    });
  }

  function showScreen(name) {
    document.querySelectorAll(".screen").forEach((s) => s.classList.remove("active"));
    const target = el("screen-" + name);
    if (target) target.classList.add("active");
  }

  function toast(msg) {
    const node = el("toast");
    node.textContent = msg;
    node.classList.add("show");
    clearTimeout(node._t);
    node._t = setTimeout(() => node.classList.remove("show"), 2600);
  }

  function handleNotice(room) {
    const notice = room && room.notice;
    if (!notice) return;
    const name = room.notice_name || "";
    if (notice !== "time_up" && state.me && name === state.me.name) return;
    const keys = {
      time_up: "noticeTimeUp",
      player_away: "noticeAway",
      player_back: "noticeBack",
      player_left: "noticeLeft",
    };
    if (keys[notice]) toast(tx(keys[notice], { name }));
  }

  function saveSession() {
    if (!state.token) return;
    sessionStorage.setItem(
      SESSION_KEY,
      JSON.stringify({ token: state.token, lang: state.lang })
    );
  }

  function clearSession() {
    sessionStorage.removeItem(SESSION_KEY);
    state.token = null;
    state.me = null;
    state.room = null;
    state.answered = false;
  }

  function roomUrl(id) {
    const url = new URL(window.location.href);
    url.searchParams.set("room", id);
    return url.toString();
  }

  function initials(name) {
    return (name || "?").trim().slice(0, 1).toUpperCase();
  }

  function playerRow(p, extra) {
    const you = state.me && p.id === state.me.id;
    const badges = [];
    if (you) badges.push(tx("you"));
    if (state.room && p.id === state.room.host_id) badges.push(tx("host"));
    if (!p.connected) badges.push(tx("away"));
    return (
      '<div class="player">' +
      '<div class="avatar">' + initials(p.name) + "</div>" +
      '<div class="meta"><strong dir="auto">' + escapeHtml(p.name) + "</strong>" +
      '<span class="badge">' + badges.join(" · ") + "</span></div>" +
      '<div class="score">' + (extra != null ? extra : p.score) + "</div></div>"
    );
  }

  function escapeHtml(s) {
    return String(s)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function setInGameChrome(on) {
    el("scoresBtn").hidden = !on;
    el("exitBtn").hidden = !on;
  }

  function updateScoreChip(room) {
    if (!room || !state.me) return;
    const me = room.players.find((p) => p.id === state.me.id);
    el("scoreSummary").textContent = me ? me.score : 0;
  }

  function renderPlayers(targetId, room) {
    el(targetId).innerHTML = room.players
      .slice()
      .sort((a, b) => b.score - a.score)
      .map((p) => playerRow(p))
      .join("");
  }

  function stopTimer() {
    const bar = el("timerBar");
    bar.style.transition = "none";
    bar.style.transform = "scaleX(1)";
    el("timer").classList.remove("on");
    state.timerToken = null;
  }

  function startTimer(remaining, token, total) {
    if (token && state.timerToken === token) return;
    state.timerToken = token || "tick";
    total = total || 20;
    const left = Math.max(0, remaining == null ? total : remaining);
    const bar = el("timerBar");
    el("timer").classList.add("on");
    bar.style.transition = "none";
    bar.style.transform = "scaleX(" + left / total + ")";
    requestAnimationFrame(() => {
      bar.style.transition = "transform " + left + "s linear";
      bar.style.transform = "scaleX(0)";
    });
  }

  function renderHome() {
    setInGameChrome(false);
    stopTimer();
    showScreen("home");
    const params = new URLSearchParams(window.location.search);
    const room = params.get("room");
    if (room) el("roomCode").value = room.toUpperCase();
  }

  function renderRounds(room, isHost) {
    const grid = el("roundsGrid");
    grid.innerHTML = "";
    [1, 2, 3, 5].forEach((n) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "lang-btn" + (n === room.rounds ? " active" : "");
      btn.textContent = n;
      btn.disabled = !isHost;
      btn.addEventListener("click", () => socket.emit("set_rounds", { rounds: n }));
      grid.appendChild(btn);
    });
  }

  function renderLobby(room) {
    setInGameChrome(true);
    stopTimer();
    showScreen("lobby");
    el("roomLabel").textContent = room.id;
    const isHost = state.me && state.me.id === room.host_id;
    el("startBtn").hidden = !isHost;
    el("startBtn").disabled = room.players.filter((p) => p.connected).length < 2;
    el("lobbyHint").textContent = isHost
      ? room.players.filter((p) => p.connected).length < 2
        ? tx("needPlayers")
        : ""
      : tx("waitingHost");
    renderPlayers("lobbyPlayers", room);
    renderRounds(room, isHost);
    updateScoreChip(room);
  }

  function renderQuestion(room) {
    setInGameChrome(true);
    stopTimer();
    showScreen("question");
    const asker = room.players.find((p) => p.id === room.asker_id);
    const mine = state.me && state.me.id === room.asker_id;
    el("questionTitle").textContent = mine ? tx("yourTurn") : tx("waitingAsker", { name: asker ? asker.name : "" });
    el("questionHint").textContent = mine ? tx("writeQuestion") : "";
    el("questionForm").hidden = !mine;
    el("questionWait").hidden = mine;
    if (mine) el("questionText").focus();
    updateScoreChip(room);
  }

  function renderAnswering(room) {
    setInGameChrome(true);
    showScreen("answering");
    el("answerQuestion").textContent = room.question;
    const mineAsker = state.me && state.me.id === room.asker_id;
    const already = state.answered;
    el("answerMeta").textContent = tx("answersIn", {
      count: room.answer_count || 0,
      total: room.answer_total || 0,
    });
    if (mineAsker) {
      el("answerForm").hidden = true;
      el("answerWait").hidden = false;
      el("answerWaitText").textContent = tx("askerWait");
    } else if (already) {
      el("answerForm").hidden = true;
      el("answerWait").hidden = false;
      el("answerWaitText").textContent = tx("submitted");
    } else {
      el("answerForm").hidden = false;
      el("answerWait").hidden = true;
    }
    startTimer(room.remaining, room.asker_id + ":" + room.question, room.phase_seconds);
    updateScoreChip(room);
  }

  function renderRanking(room) {
    setInGameChrome(true);
    stopTimer();
    showScreen("ranking");
    const asker = room.players.find((p) => p.id === room.asker_id);
    const mine = state.me && state.me.id === room.asker_id;
    el("rankingTitle").textContent = mine ? tx("rankingTitle") : tx("rankingWait", { name: asker ? asker.name : "" });
    el("rankQuestion").textContent = room.question;
    const list = el("rankList");
    if (!room.answers || !room.answers.length) {
      list.innerHTML = '<p class="hint">' + tx("noAnswers") + "</p>";
      return;
    }
    list.innerHTML = room.answers
      .map((a) => {
        const body = mine
          ? "<p dir=\"auto\">" + escapeHtml(a.text || "") + "</p>" +
            (a.rated
              ? '<p class="hint">' + tx(a.rating === "half" ? "half" : a.rating) + "</p>"
              : '<div class="rate-row">' +
                rateBtn("correct", a.player_id) +
                rateBtn("half", a.player_id) +
                rateBtn("wrong", a.player_id) +
                "</div>")
          : '<p class="hint">' + escapeHtml(a.name) + (a.rated ? " · " + tx(a.rating === "half" ? "half" : a.rating) : "") + "</p>";
        return '<div class="answer-card"><strong dir="auto">' + escapeHtml(a.name) + "</strong>" + body + "</div>";
      })
      .join("");
    if (mine) {
      list.querySelectorAll("[data-rate]").forEach((btn) => {
        btn.addEventListener("click", () => {
          socket.emit("rate_answer", {
            player_id: btn.getAttribute("data-pid"),
            rating: btn.getAttribute("data-rate"),
          });
        });
      });
    }
    updateScoreChip(room);
  }

  function rateBtn(kind, pid) {
    return (
      '<button class="rate ' + kind + '" type="button" data-rate="' + kind + '" data-pid="' + pid + '">' +
      tx(kind === "half" ? "half" : kind) +
      "</button>"
    );
  }

  function renderScoring(room) {
    setInGameChrome(true);
    showScreen("scoring");
    el("scoreQuestion").textContent = room.question;
    const rows = (room.last_round || []).map(
      (item) =>
        '<div class="answer-card"><strong dir="auto">' + escapeHtml(item.name) + "</strong>" +
        '<p dir="auto">' + escapeHtml(item.answer || "") + "</p>" +
        '<p class="hint verdict ' + escapeHtml(item.rating) + '">' + tx(item.rating) +
        " · " + tx("points", { n: item.points }) + "</p></div>"
    );
    el("scoreList").innerHTML = rows.join("") || '<div class="player-list">' + renderPlayersHtml(room) + "</div>";
    startTimer(room.remaining, "score:" + room.turns_played + ":" + room.asker_id, room.phase_seconds);
    updateScoreChip(room);
  }

  function renderFinished(room) {
    setInGameChrome(true);
    stopTimer();
    showScreen("finished");
    const winners = room.players.filter((p) => (room.winner_ids || []).includes(p.id));
    el("winnerBanner").textContent = !winners.length
      ? ""
      : winners.length === 1
      ? tx("winnerOne", { name: winners[0].name })
      : tx("winnerTie", { names: winners.map((w) => w.name).join(" · ") });
    renderPlayers("finalList", room);
    const isHost = state.me && state.me.id === room.host_id;
    el("playAgainBtn").hidden = !isHost;
    el("finishedHint").textContent = isHost ? "" : tx("waitingHost");
    updateScoreChip(room);
  }

  function renderPlayersHtml(room) {
    return room.players.map((p) => playerRow(p)).join("");
  }

  function renderProgress(room) {
    const node = el("turnProgress");
    const live = ["question", "answering", "ranking", "scoring"].includes(room.phase);
    node.hidden = !(live && room.turns_total);
    if (!node.hidden) {
      node.textContent = tx("turnProgress", {
        n: Math.min(room.turns_played + 1, room.turns_total),
        total: room.turns_total,
      });
    }
  }

  function renderRoom(room) {
    state.room = room;
    state.answered = !!(room.has_answered || (room.phase === "answering" && state.answered));
    if (room.phase !== "answering") state.answered = false;
    const isHost = !!(state.me && state.me.id === room.host_id);
    el("endGameBtn").hidden = !(isHost && !["lobby", "finished"].includes(room.phase));
    renderProgress(room);
    if (room.phase === "lobby") renderLobby(room);
    else if (room.phase === "question") renderQuestion(room);
    else if (room.phase === "answering") renderAnswering(room);
    else if (room.phase === "ranking") renderRanking(room);
    else if (room.phase === "scoring") renderScoring(room);
    else if (room.phase === "finished") renderFinished(room);
    renderPlayers("sheetPlayers", room);
  }

  function nameValue() {
    return el("playerName").value.trim();
  }

  el("createBtn").addEventListener("click", () => {
    if (nameValue().length < 2) return toast(tx("nameShort"));
    socket.emit("create_room", { name: nameValue() });
  });

  el("joinBtn").addEventListener("click", () => {
    if (nameValue().length < 2) return toast(tx("nameShort"));
    const code = el("roomCode").value.trim().toUpperCase();
    if (!code) return toast(tx("roomNotFound"));
    socket.emit("join_room", { name: nameValue(), room_id: code });
  });

  el("startBtn").addEventListener("click", () => socket.emit("start_game"));
  el("playAgainBtn").addEventListener("click", () => socket.emit("play_again"));
  el("endGameBtn").addEventListener("click", () => {
    if (!confirm(tx("endGameConfirm"))) return;
    el("scoreSheet").classList.remove("open");
    socket.emit("end_game");
  });

  el("sendQuestionBtn").addEventListener("click", () => {
    const text = el("questionText").value.trim();
    if (!text) return toast(tx("emptyQuestion"));
    socket.emit("submit_question", { text });
    el("questionText").value = "";
  });

  el("sendAnswerBtn").addEventListener("click", () => {
    const text = el("answerText").value.trim();
    if (!text) return toast(tx("emptyAnswer"));
    state.answered = true;
    socket.emit("submit_answer", { text });
    el("answerText").value = "";
    if (state.room) renderAnswering(state.room);
  });

  el("inviteBtn").addEventListener("click", async () => {
    if (!state.room) return;
    const link = roomUrl(state.room.id);
    if (navigator.share && /Android|iPhone|iPad|Mobi/i.test(navigator.userAgent)) {
      try {
        await navigator.share({ title: tx("appTitle"), url: link });
        return;
      } catch (err) {
        if (err && err.name === "AbortError") return;
      }
    }
    try {
      await navigator.clipboard.writeText(link);
      toast(tx("copied"));
    } catch {
      toast(tx("copyFailed") + ": " + link);
    }
  });

  el("scoresBtn").addEventListener("click", () => el("scoreSheet").classList.add("open"));
  el("scoreSheet").addEventListener("click", (e) => {
    if (e.target.id === "scoreSheet") el("scoreSheet").classList.remove("open");
  });

  el("exitBtn").addEventListener("click", () => {
    if (!confirm(tx("exitConfirm"))) return;
    socket.emit("leave_room");
    clearSession();
    history.replaceState({}, "", "/");
    renderHome();
  });

  socket.on("connect", () => {
    el("connDot").classList.remove("off");
    const saved = sessionStorage.getItem(SESSION_KEY);
    if (saved) {
      try {
        const data = JSON.parse(saved);
        if (data.token) {
          toast(tx("reconnecting"));
          socket.emit("reconnect_session", { session_token: data.token });
        }
      } catch {}
    }
  });

  socket.on("disconnect", () => {
    el("connDot").classList.add("off");
    toast(tx("offline"));
  });

  socket.on("joined", (data) => {
    state.me = data.player;
    state.token = data.session_token;
    saveSession();
    if (data.reconnected) toast(tx("reconnected"));
  });

  socket.on("state", (room) => {
    if (room && room.id) {
      const url = new URL(window.location.href);
      if (url.searchParams.get("room") !== room.id) {
        url.searchParams.set("room", room.id);
        history.replaceState({}, "", url);
      }
    }
    handleNotice(room);
    renderRoom(room);
  });

  socket.on("left", () => {
    clearSession();
    renderHome();
  });

  socket.on("error", (err) => {
    const key = ERROR_KEYS[(err && err.code) || ""] || "error";
    toast(tx(key));
    if (err && err.code === "session_expired") {
      clearSession();
      renderHome();
    }
  });

  setInterval(() => {
    if (socket.connected) socket.emit("ping_alive");
  }, 8000);

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && socket.connected && state.token) {
      socket.emit("reconnect_session", { session_token: state.token });
    }
  });

  applyI18n();
  renderHome();
})();
