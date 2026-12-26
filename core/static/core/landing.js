/* Движение на лендинге. Правила:
   - двигается только то, что объясняет: фигуры и графики, а не каждый блок;
   - без JS и при «уменьшить движение» вся страница видна и работает;
   - теоремой можно управлять мышью, пальцем и стрелками клавиатуры. */
(function () {
  "use strict";

  var calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var hasGsap = typeof window.gsap !== "undefined";
  var animate = hasGsap && !calm;

  // --- Теорема Пифагора ----------------------------------------------------
  // Большой квадрат со стороной a + b, в нём четыре одинаковых треугольника.
  // Они только сдвигаются, поэтому жёлтый остаток по площади не меняется:
  // сначала это c², после сдвига — a² + b².

  var SIDE = 320;   // сторона большого квадрата в единицах SVG
  var UNITS = 8;    // она же в «клетках»: a + b = 8

  function setUpProof(root) {
    var svg = root.querySelector("svg");
    var triangles = root.querySelectorAll("[data-triangle]");
    var handle = root.querySelector("[data-handle]");
    var button = root.querySelector("[data-toggle]");
    var captions = root.querySelectorAll("[data-caption]");
    var part = function (name) { return root.querySelector("[data-" + name + "]"); };
    var decimal = new Intl.NumberFormat(document.documentElement.lang || "ru", { maximumFractionDigits: 2 });

    // a — длина катета в клетках; m1..m3 — насколько сдвинут каждый треугольник.
    var state = { a: 3, m1: 0, m2: 0, m3: 0 };
    var moved = false;
    var timeline = null;

    function place(node, x, y) {
      node.setAttribute("x", x);
      node.setAttribute("y", y);
    }

    function draw() {
      var a = state.a / UNITS * SIDE;
      var b = SIDE - a;
      var s = SIDE;
      var shapes = [
        [[0, 0], [a, 0], [0, b], 0, 0],
        [[s, s], [b, s], [s, a], -b * state.m1, -a * state.m1],
        [[s, 0], [s, a], [a, 0], 0, b * state.m2],
        [[0, s], [0, b], [b, s], a * state.m3, 0],
      ];
      shapes.forEach(function (shape, i) {
        var points = shape.slice(0, 3).map(function (p) {
          return (p[0] + shape[3]) + "," + (p[1] + shape[4]);
        });
        triangles[i].setAttribute("points", points.join(" "));
      });

      handle.setAttribute("transform", "translate(" + a + " 0)");
      place(part("dim-a-top"), a / 2, -16);
      place(part("dim-b-top"), a + b / 2, -16);
      place(part("dim-b-left"), -18, b / 2 + 8);
      place(part("dim-a-left"), -18, b + a / 2 + 8);

      // Подписи площадей: c² гаснет в начале хода, a² и b² появляются в конце.
      var before = Math.max(0, 1 - state.m1 * 3);
      var after = Math.max(0, state.m3 * 3 - 2);
      part("area-c").setAttribute("opacity", before);
      part("area-a").setAttribute("opacity", after);
      part("area-b").setAttribute("opacity", after);
      place(part("area-c"), s / 2, s / 2 + 14);
      place(part("area-b"), a + b / 2, b / 2 + 14);
      place(part("area-a"), a / 2, b + a / 2 + 14);
      part("area-a").style.fontSize = Math.min(42, a * 0.42) + "px";
    }

    function writeNumbers() {
      var a = state.a;
      var b = UNITS - a;
      part("value-c").textContent = decimal.format(a * a + b * b);
      part("value-a").textContent = decimal.format(a * a);
      part("value-b").textContent = decimal.format(b * b);
      handle.setAttribute("aria-valuenow", a);
      handle.setAttribute("aria-valuetext", "a = " + decimal.format(a) + ", b = " + decimal.format(b));
    }

    function setA(value) {
      // Шаг 0,1 клетки: тогда квадраты укладываются в два знака и равенство
      // на экране сходится точно, без ошибок округления.
      state.a = Math.round(Math.min(4, Math.max(2, value)) * 10) / 10;
      draw();
      writeNumbers();
    }

    function setMoved(next) {
      moved = next;
      button.textContent = moved ? button.dataset.back : button.dataset.go;
      captions.forEach(function (node) {
        node.hidden = (node.dataset.caption === "after") !== moved;
      });
      if (timeline) { timeline.kill(); }
      if (!animate) {
        state.m1 = state.m2 = state.m3 = moved ? 1 : 0;
        draw();
        return;
      }
      // Порядок важен: первый освобождает место второму, второй — третьему.
      // Назад едут в обратном порядке, иначе фигуры пройдут друг сквозь друга.
      var order = moved ? ["m1", "m2", "m3"] : ["m3", "m2", "m1"];
      timeline = gsap.timeline({ onUpdate: draw });
      order.forEach(function (key, i) {
        var step = { duration: 0.85, ease: "power3.inOut" };
        step[key] = moved ? 1 : 0;
        timeline.to(state, step, i * 0.7);
      });
    }

    function pointerToA(event) {
      var point = new DOMPoint(event.clientX, event.clientY)
        .matrixTransform(svg.getScreenCTM().inverse());
      return point.x / SIDE * UNITS;
    }

    handle.addEventListener("pointerdown", function (event) {
      handle.setPointerCapture(event.pointerId);
      handle.classList.add("is-dragging");
    });
    handle.addEventListener("pointermove", function (event) {
      if (handle.hasPointerCapture(event.pointerId)) { setA(pointerToA(event)); }
    });
    ["pointerup", "pointercancel"].forEach(function (name) {
      handle.addEventListener(name, function () { handle.classList.remove("is-dragging"); });
    });
    handle.addEventListener("keydown", function (event) {
      var steps = { ArrowLeft: -0.1, ArrowDown: -0.1, ArrowRight: 0.1, ArrowUp: 0.1 };
      if (event.key in steps) {
        event.preventDefault();
        setA(state.a + steps[event.key]);
      }
    });

    var touched = false;
    button.addEventListener("click", function () {
      touched = true;
      setMoved(!moved);
    });

    root.querySelector("[data-controls]").hidden = false;
    handle.removeAttribute("display");
    setA(state.a);

    // Один раз показываем ход сами. Дальше фигура стоит, пока её не тронут.
    if (animate) {
      gsap.delayedCall(1.5, function () { if (!touched) { setMoved(true); } });
    }
  }

  document.querySelectorAll("[data-proof]").forEach(setUpProof);

  // --- Число из нулей и единиц ----------------------------------------------
  // Каждый разряд — фигура из стольких клеток, сколько он стоит. Число равно
  // количеству закрашенных клеток.

  document.querySelectorAll("[data-bits]").forEach(function (root) {
    var bits = Array.from(root.querySelectorAll("[data-weight]"));

    function draw() {
      var on = bits.filter(function (bit) { return bit.getAttribute("aria-pressed") === "true"; });
      var weights = on.map(function (bit) { return Number(bit.dataset.weight); });
      var total = weights.reduce(function (sum, weight) { return sum + weight; }, 0);
      bits.forEach(function (bit) {
        bit.querySelector("[data-digit]").textContent = on.includes(bit) ? "1" : "0";
      });
      root.querySelector("[data-binary]").textContent = bits.map(function (bit) {
        return on.includes(bit) ? "1" : "0";
      }).join("");
      // Из одного слагаемого суммы не получается: 8 = 8 читается странно.
      root.querySelector("[data-sum]").textContent = weights.length > 1 ? weights.join(" + ") + " = " : "";
      root.querySelector("[data-total]").textContent = total;
    }

    bits.forEach(function (bit) {
      bit.disabled = false;
      bit.addEventListener("click", function () {
        bit.setAttribute("aria-pressed", bit.getAttribute("aria-pressed") === "true" ? "false" : "true");
        draw();
      });
    });
    root.querySelector("[data-controls]").hidden = false;
  });

  // --- Карта экзамена: задача по номеру --------------------------------------

  document.querySelectorAll("[data-exam]").forEach(function (exam) {
    var links = exam.querySelectorAll("[data-task-link]");
    exam.classList.add("is-live");

    function select(link) {
      links.forEach(function (other) {
        var chosen = other === link;
        if (chosen) { other.setAttribute("aria-current", "true"); } else { other.removeAttribute("aria-current"); }
        document.querySelector(other.hash).classList.toggle("is-open", chosen);
      });
    }

    function show(link) {
      exam.open = true;
      select(link);
      var task = document.querySelector(link.hash);
      task.focus({ preventScroll: true });
      task.scrollIntoView({ block: "nearest" });
    }

    // На широком экране место справа не пустует: сразу видна первая задача.
    exam.addEventListener("toggle", function () {
      if (exam.open && !exam.querySelector(".exam-task.is-open") && window.matchMedia("(min-width: 1024px)").matches) {
        select(links[0]);
      }
    });

    links.forEach(function (link) {
      link.addEventListener("click", function (event) {
        event.preventDefault();
        show(link);
      });
      // Ссылкой на задачу можно поделиться: /ru/oge/#task-15.
      if (link.hash === window.location.hash) { show(link); }
    });
  });

  // «Хочу понять эту задачу»: ссылка сама ведёт к форме, здесь дописываем в неё,
  // о какой задаче речь. Набранное человеком не стираем.
  var asked = "";
  document.querySelectorAll("[data-ask]").forEach(function (link) {
    link.addEventListener("click", function () {
      var goal = document.querySelector("#lead-form [name=goal]");
      if (!goal) { return; }
      var own = asked ? goal.value.replace(asked, "").trim() : goal.value.trim();
      asked = link.dataset.ask;
      goal.value = own ? own + "\n" + asked : asked;
    });
  });

  // --- Мобильное меню ------------------------------------------------------

  document.querySelectorAll("[data-menu]").forEach(function (menu) {
    menu.addEventListener("click", function (event) {
      if (event.target.closest("a")) { menu.open = false; }
    });
    document.addEventListener("click", function (event) {
      if (!menu.contains(event.target)) { menu.open = false; }
    });
    menu.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        menu.open = false;
        menu.querySelector("summary").focus();
      }
    });
  });

  var title = document.querySelector("[data-hero-title]");

  function showTitle() {
    if (title) { title.style.visibility = "visible"; title.style.animation = "none"; }
  }

  if (!animate) { showTitle(); return; }

  // --- Заголовок: строки выезжают из-под маски -----------------------------

  gsap.registerPlugin(ScrollTrigger, SplitText);

  // Ждём шрифт: иначе строки разобьются по ширине запасного.
  document.fonts.ready.then(function () {
    showTitle();
    if (!title) { return; }
    SplitText.create(title, {
      type: "lines",
      mask: "lines",
      // Запас, чтобы маска не срезала хвосты у «у», «щ» и точки над «й».
      linesClass: "hero-line",
      onSplit: function (split) {
        gsap.set(split.masks, { paddingBottom: "0.14em", marginBottom: "-0.14em", paddingTop: "0.1em", marginTop: "-0.1em" });
        return gsap.from(split.lines, {
          yPercent: 125,
          duration: 0.95,
          stagger: 0.09,
          ease: "power4.out",
          onComplete: function () { split.revert(); },
        });
      },
    });
  });

  // --- Направления: чертёж рисуется, потом закрашивается --------------------

  document.querySelectorAll("[data-figure]").forEach(function (figure) {
    var strokes = figure.querySelectorAll("[pathLength]");
    var fills = figure.querySelectorAll("[data-fill]");
    var timeline = gsap.timeline({
      scrollTrigger: { trigger: figure, start: "top 85%", once: true },
    });
    timeline
      .fromTo(strokes, { strokeDasharray: 1, strokeDashoffset: 1 },
        { strokeDashoffset: 0, duration: 0.9, stagger: 0.12, ease: "power2.inOut",
          // Убираем пунктир: у скруглённых концов он оставляет щель.
          onComplete: function () { gsap.set(strokes, { clearProps: "strokeDasharray,strokeDashoffset" }); } })
      .from(fills, { scale: 0, transformOrigin: "50% 50%", duration: 0.55, stagger: 0.07, ease: "back.out(1.6)" }, 0.35);

    var row = figure.closest("[data-row]");
    if (row && window.matchMedia("(hover: hover)").matches) {
      row.addEventListener("mouseenter", function () {
        if (!timeline.isActive() && timeline.progress() === 1) { timeline.restart(); }
      });
    }
  });

  // --- Ход занятий: кривая растёт вместе с прокруткой -----------------------

  var steps = document.querySelector("[data-steps]");
  if (steps) {
    var line = steps.querySelector("[data-steps-line]");
    var media = gsap.matchMedia();
    media.add("(min-width: 1024px)", function () {
      gsap.fromTo(line, { clipPath: "inset(-20px 100% -20px 0)" }, {
        clipPath: "inset(-20px 0% -20px 0)", ease: "none",
        scrollTrigger: { trigger: steps, start: "top 80%", end: "top 25%", scrub: 0.6 },
      });
    });
    media.add("(max-width: 1023px)", function () {
      gsap.from(line, {
        scaleY: 0, ease: "none",
        scrollTrigger: { trigger: steps, start: "top 75%", end: "bottom 65%", scrub: 0.6 },
      });
    });
  }
})();
