(function () {
  "use strict";

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        var value = attrs[key];
        if (key === "text") {
          node.textContent = value;
        } else if (key === "className") {
          node.className = value;
        } else if (key.indexOf("on") === 0 && typeof value === "function") {
          node.addEventListener(key.slice(2), value);
        } else if (value === true) {
          node.setAttribute(key, "");
        } else if (value !== false && value !== null && value !== undefined) {
          node.setAttribute(key, value);
        }
      });
    }
    (children || []).forEach(function (child) {
      if (child === null || child === undefined) {
        return;
      }
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    });
    return node;
  }

  var EDITOR_LANG = (function () {
    try {
      var saved = localStorage.getItem("flowwright.console.lang");
      if (saved === "zh" || saved === "en") return saved;
    } catch (_error) {
      // localStorage can be unavailable; fall back to the browser language.
    }
    return String(navigator.language || "en").toLowerCase().indexOf("zh") === 0 ? "zh" : "en";
  })();

  function localizeText(value) {
    if (value === null || value === undefined) return "";
    if (typeof value === "string") return value;
    if (typeof value === "object" && !Array.isArray(value)) {
      var entries = Object.keys(value)
        .filter(function (key) { return typeof value[key] === "string"; })
        .map(function (key) { return [key.replace(/_/g, "-").toLowerCase(), value[key]]; });
      if (!entries.length) return "";
      var wanted = EDITOR_LANG.toLowerCase();
      var exact = entries.filter(function (item) { return item[0] === wanted; })[0];
      if (exact && exact[1].trim()) return exact[1];
      var base = wanted.split("-")[0];
      var baseExact = entries.filter(function (item) { return item[0] === base; })[0];
      if (baseExact && baseExact[1].trim()) return baseExact[1];
      var prefixed = entries.filter(function (item) { return item[0].split("-")[0] === base && item[1]; })[0];
      if (prefixed && prefixed[1].trim()) return prefixed[1];
      var fallback = entries.filter(function (item) { return item[0] === "default"; })[0];
      if (fallback && fallback[1].trim()) return fallback[1];
      var any = entries.filter(function (item) { return item[1]; })[0];
      return any && any[1].trim() ? any[1] : "";
    }
    return String(value);
  }

  function localizedField(label, holder, key, placeholder) {
    var input = el("input", { type: "text", spellcheck: "false" });
    input.value = localizeText(holder[key]);
    if (placeholder) input.placeholder = placeholder;
    input.addEventListener("input", function () {
      var current = holder[key];
      if (current && typeof current === "object" && !Array.isArray(current)) {
        var wanted = EDITOR_LANG.toLowerCase();
        var targetKey = Object.keys(current).filter(function (item) {
          var normalized = item.replace(/_/g, "-").toLowerCase();
          return normalized === wanted || normalized.indexOf(wanted + "-") === 0;
        })[0];
        if (!targetKey) targetKey = EDITOR_LANG === "zh" ? "zh-CN" : "en";
        if (input.value.trim()) current[targetKey] = input.value;
        else delete current[targetKey];
        if (!Object.keys(current).length) delete holder[key];
      } else {
        setOrDelete(holder, key, input.value);
      }
    });
    return el("div", { className: "ed-field" }, [
      el("label", { text: label }),
      input,
    ]);
  }

  var state = {
    schema: null,
    actions: {},
    flows: [],
    flowId: null,
    doc: null,
    path: null,
    editable: false,
  };

  function status(message, kind) {
    var node = document.getElementById("status");
    node.textContent = message;
    node.className = "ed-status" + (kind ? " " + kind : "");
  }

  function showDiagnostics(rows) {
    var root = document.getElementById("diagnostics");
    root.textContent = "";
    (rows || []).forEach(function (row) {
      var where = row.pointer ? " " + row.pointer : "";
      var node = el("div", { className: "ed-diagnostic" }, [
        el("code", { text: row.code || "ERROR" }),
        document.createTextNode(where + " " + (row.message || "")),
      ]);
      root.appendChild(node);
    });
  }

  function jsonField(label, value, onValue, opts) {
    opts = opts || {};
    var textarea = el("textarea", { rows: String(opts.rows || 3), spellcheck: "false" });
    textarea.value = value === undefined ? "" : JSON.stringify(value, null, 2);
    var field = el("div", { className: "ed-field" }, [
      el("label", { text: label }),
      textarea,
    ]);
    textarea.addEventListener("input", function () {
      var raw = textarea.value.trim();
      if (raw === "") {
        field.classList.remove("invalid");
        onValue(undefined);
        return;
      }
      try {
        var parsed = JSON.parse(raw);
        field.classList.remove("invalid");
        onValue(parsed);
      } catch (_error) {
        field.classList.add("invalid");
      }
    });
    return field;
  }

  function textField(label, value, onInput, placeholder) {
    var input = el("input", { type: "text", spellcheck: "false" });
    input.value = value === undefined || value === null ? "" : String(value);
    if (placeholder) {
      input.placeholder = placeholder;
    }
    input.addEventListener("input", function () {
      onInput(input.value);
    });
    return el("div", { className: "ed-field" }, [
      el("label", { text: label }),
      input,
    ]);
  }

  function numberField(label, value, onInput) {
    var input = el("input", { type: "number" });
    input.value = value === undefined || value === null ? "" : String(value);
    input.addEventListener("input", function () {
      if (input.value === "") {
        onInput(undefined);
      } else {
        var parsed = Number(input.value);
        onInput(isFinite(parsed) ? parsed : input.value);
      }
    });
    return el("div", { className: "ed-field" }, [
      el("label", { text: label }),
      input,
    ]);
  }

  function setOrDelete(obj, key, value) {
    if (value === undefined || value === null || value === "") {
      delete obj[key];
    } else {
      obj[key] = value;
    }
  }

  function argsField(step, action) {
    var properties = (action && action.args && action.args.properties) || {};
    var grid = el("div", { className: "ed-grid" });
    var names = Object.keys(properties);
    if (!names.length) {
      return el("div", { className: "ed-field" }, [
        el("label", { text: "args (object schema has no declared properties; edit as JSON)" }),
        jsonField("args", step.args || {}, function (value) {
          step.args = value || {};
        }, { rows: 3 }),
      ]);
    }
    names.forEach(function (name) {
      var prop = properties[name] || {};
      var current = step.args ? step.args[name] : undefined;
      var holder;
      var types = Array.isArray(prop.type) ? prop.type : [prop.type];
      if (prop.enum && prop.enum.length) {
        var select = el("select");
        select.appendChild(el("option", { value: "", text: "" }));
        prop.enum.forEach(function (option) {
          select.appendChild(el("option", { value: String(option), text: String(option) }));
          if (current !== undefined && String(current) === String(option)) {
            select.value = String(option);
          }
        });
        select.addEventListener("change", function () {
          var match = null;
          prop.enum.forEach(function (option) {
            if (String(option) === select.value) {
              match = option;
            }
          });
          if (!step.args) {
            step.args = {};
          }
          setOrDelete(step.args, name, match === null ? undefined : match);
        });
        holder = el("div", { className: "ed-field" }, [
          el("label", { text: name + (prop.type === "string" || !prop.type ? "" : " (" + prop.type + ")") }),
          select,
        ]);
      } else if (types.indexOf("boolean") >= 0 && types.length === 1) {
        var box = el("input", { type: "checkbox" });
        box.checked = current === true;
        box.addEventListener("change", function () {
          if (!step.args) {
            step.args = {};
          }
          setOrDelete(step.args, name, box.checked ? true : undefined);
        });
        holder = el("div", { className: "ed-field" }, [
          el("label", { text: name + " (boolean)" }),
          box,
        ]);
      } else if ((types.indexOf("number") >= 0 || types.indexOf("integer") >= 0) && typeof current !== "string") {
        var input = el("input", { type: "number" });
        input.value = current === undefined || current === null ? "" : String(current);
        input.addEventListener("input", function () {
          if (!step.args) {
            step.args = {};
          }
          setOrDelete(step.args, name, input.value === "" ? undefined : Number(input.value));
        });
        holder = el("div", { className: "ed-field" }, [
          el("label", { text: name + " (" + (types[0] || "number") + ")" }),
          input,
        ]);
      } else if (typeof current === "string" || current === undefined) {
        var text = el("input", { type: "text", spellcheck: "false" });
        text.value = current === undefined || current === null ? "" : String(current);
        text.addEventListener("input", function () {
          if (!step.args) {
            step.args = {};
          }
          setOrDelete(step.args, name, text.value === "" ? undefined : text.value);
        });
        holder = el("div", { className: "ed-field" }, [
          el("label", { text: name + " (" + (prop.type || "any") + ")" }),
          text,
        ]);
      } else {
        var area = el("input", { type: "text", spellcheck: "false" });
        area.value = typeof current === "string" ? current : JSON.stringify(current);
        var field = el("div", { className: "ed-field" }, [
          el("label", { text: name + " (JSON or ${expression})" }),
          area,
        ]);
        area.addEventListener("input", function () {
          var raw = area.value.trim();
          if (!step.args) {
            step.args = {};
          }
          if (raw === "") {
            delete step.args[name];
            field.classList.remove("invalid");
            return;
          }
          if (raw.indexOf("${") !== -1) {
            step.args[name] = area.value;
            field.classList.remove("invalid");
            return;
          }
          try {
            step.args[name] = JSON.parse(raw);
            field.classList.remove("invalid");
          } catch (_error) {
            field.classList.add("invalid");
          }
        });
        holder = field;
      }
      grid.appendChild(holder);
    });
    return grid;
  }

  function payloadEditor(step, index) {
    var kind = step.kind;
    var container = el("div", {});
    if (kind === "call") {
      var names = Object.keys(state.actions).sort();
      var select = el("select");
      select.appendChild(el("option", { value: "", text: "(choose Action)" }));
      if (step.call && names.indexOf(step.call) === -1) {
        select.appendChild(el("option", { value: step.call, text: step.call + " (unknown)" }));
      }
      names.forEach(function (name) {
        select.appendChild(el("option", { value: name, text: name }));
      });
      select.value = step.call || "";
      select.addEventListener("change", function () {
        step.call = select.value;
        step.args = {};
        render();
      });
      container.appendChild(el("div", { className: "ed-field" }, [
        el("label", { text: "Action" }),
        select,
      ]));
      container.appendChild(argsField(step, state.actions[step.call]));
      container.appendChild(textField("bind", step.bind, function (value) {
        setOrDelete(step, "bind", value);
      }, "result variable"));
    } else if (kind === "let") {
      var valueText = step.value;
      var valueArea = el("textarea", { rows: "2", spellcheck: "false" });
      valueArea.value = typeof valueText === "string" ? valueText : JSON.stringify(valueText);
      var valueField = el("div", { className: "ed-field" }, [
        el("label", { text: "value (JSON or ${expression})" }),
        valueArea,
      ]);
      valueArea.addEventListener("input", function () {
        var raw = valueArea.value;
        try {
          step.value = JSON.parse(raw);
          valueField.classList.remove("invalid");
        } catch (_error) {
          if (raw.indexOf("${") !== -1) {
            step.value = raw;
            valueField.classList.remove("invalid");
          } else {
            valueField.classList.add("invalid");
          }
        }
      });
      container.appendChild(textField("let", step.let, function (value) {
        step.let = value;
      }, "binding name"));
      container.appendChild(valueField);
    } else if (kind === "expect") {
      container.appendChild(jsonField("expect (assertion object)", step.expect, function (value) {
        step.expect = value || { value: "${true}", eq: true };
      }, { rows: 5 }));
    } else if (kind === "if") {
      container.appendChild(textField("if (${...})", step["if"], function (value) {
        step["if"] = value;
      }));
      container.appendChild(jsonField("then (steps JSON)", step.then || [], function (value) {
        step.then = value || [];
      }, { rows: 4 }));
      container.appendChild(jsonField("else (steps JSON)", step.else || [], function (value) {
        step.else = value || [];
      }, { rows: 4 }));
    } else if (kind === "foreach") {
      container.appendChild(textField("foreach (${...})", step.foreach, function (value) {
        step.foreach = value;
      }));
      container.appendChild(textField("as", step["as"], function (value) {
        step["as"] = value;
      }));
      container.appendChild(numberField("max_iterations", step.max_iterations, function (value) {
        step.max_iterations = value || 100;
      }));
      container.appendChild(jsonField("steps (steps JSON)", step.steps || [], function (value) {
        step.steps = value || [];
      }, { rows: 4 }));
    } else if (kind === "parallel") {
      container.appendChild(jsonField("parallel (object JSON)", step.parallel, function (value) {
        step.parallel = value || { branches: [[]] };
      }, { rows: 5 }));
    } else if (kind === "call_flow") {
      container.appendChild(textField("call_flow", step.call_flow, function (value) {
        step.call_flow = value;
      }));
      container.appendChild(jsonField("inputs", step.inputs || {}, function (value) {
        setOrDelete(step, "inputs", value === undefined ? undefined : value);
      }, { rows: 3 }));
      container.appendChild(jsonField("outputs (object or [{from,to}])", step.outputs, function (value) {
        setOrDelete(step, "outputs", value === undefined ? undefined : value);
      }, { rows: 3 }));
    } else if (kind === "wait") {
      container.appendChild(jsonField("wait (object JSON)", step.wait, function (value) {
        step.wait = value || { call: "", args: {}, bind: "value", until: "${true}", timeout_s: 10 };
      }, { rows: 5 }));
    } else if (kind === "await") {
      container.appendChild(jsonField("await (object JSON)", step.await, function (value) {
        step.await = value || { event: "event.name", timeout_s: 10, bind: "event" };
      }, { rows: 5 }));
    } else {
      container.appendChild(jsonField(kind + " (object JSON)", step[kind], function (value) {
        step[kind] = value;
      }, { rows: 5 }));
    }
    return container;
  }

  function modifierEditor(step) {
    var details = el("details", { className: "ed-modifiers" }, [
      el("summary", { text: "Modifiers / evidence / cleanup" }),
    ]);
    details.appendChild(textField("timeout_s", step.timeout_s, function (value) {
      setOrDelete(step, "timeout_s", value === "" ? undefined : Number(value));
    }));
    var checkLabel = el("label", { className: "ed-inline" });
    var checkbox = el("input", { type: "checkbox" });
    checkbox.checked = step.continue_on_failure === true;
    checkbox.addEventListener("change", function () {
      setOrDelete(step, "continue_on_failure", checkbox.checked ? true : undefined);
    });
    checkLabel.appendChild(checkbox);
    checkLabel.appendChild(document.createTextNode("continue_on_failure"));
    details.appendChild(el("div", { className: "ed-field" }, [checkLabel]));
    details.appendChild(jsonField("assert", step.assert, function (value) {
      setOrDelete(step, "assert", value);
    }, { rows: 3 }));
    details.appendChild(jsonField("retry", step.retry, function (value) {
      setOrDelete(step, "retry", value);
    }, { rows: 3 }));
    details.appendChild(jsonField("evidence", step.evidence, function (value) {
      setOrDelete(step, "evidence", value);
    }, { rows: 3 }));
    details.appendChild(jsonField("finally (steps JSON)", step["finally"], function (value) {
      setOrDelete(step, "finally", value);
    }, { rows: 3 }));
    return details;
  }

  function stepCard(step, index, total) {
    var kindSelect = el("select", { title: "Step kind" });
    state.schema.kinds.forEach(function (kind) {
      kindSelect.appendChild(el("option", { value: kind, text: kind }));
    });
    if (state.schema.kinds.indexOf(step.kind) === -1) {
      kindSelect.appendChild(el("option", { value: step.kind || "", text: step.kind || "(none)" }));
    }
    kindSelect.value = step.kind || "";
    kindSelect.addEventListener("change", function () {
      var oldKind = step.kind;
      if (oldKind && step[oldKind] !== undefined) {
        delete step[oldKind];
      }
      var replacement = defaultStep(kindSelect.value, "");
      var preserved = {
        kind: replacement.kind,
        id: step.id,
        description: step.description,
      };
      Object.keys(step).forEach(function (key) {
        if (["kind", "id", "description", "timeout_s", "assert", "retry", "evidence", "finally", "continue_on_failure"].indexOf(key) !== -1 || oldKind && key === oldKind) {
          return;
        }
        delete step[key];
      });
      Object.assign(step, replacement, preserved);
      if (preserved.id === undefined) {
        delete step.id;
      }
      render();
    });
    var idInput = el("input", { type: "text", placeholder: "id", spellcheck: "false", style: "max-width:140px" });
    idInput.value = step.id || "";
    idInput.addEventListener("input", function () {
      setOrDelete(step, "id", idInput.value.trim());
    });
    var description = localizedField("description", step, "description", "description");
    var head = el("div", { className: "ed-card-head" }, [
      el("span", { className: "ed-index", text: "#" + index }),
      kindSelect,
      idInput,
      description,
      el("button", { type: "button", text: "↑", title: "Move up", disabled: index === 0, onClick: function () {
        var list = state.doc.steps;
        var tmp = list[index - 1];
        list[index - 1] = list[index];
        list[index] = tmp;
        render();
      } }),
      el("button", { type: "button", text: "↓", title: "Move down", disabled: index === total - 1, onClick: function () {
        var list = state.doc.steps;
        var tmp = list[index + 1];
        list[index + 1] = list[index];
        list[index] = tmp;
        render();
      } }),
      el("button", { type: "button", text: "✕", title: "Delete step", onClick: function () {
        state.doc.steps.splice(index, 1);
        render();
      } }),
    ]);
    return el("div", { className: "ed-card" }, [
      head,
      payloadEditor(step, index),
      modifierEditor(step),
    ]);
  }

  function defaultStep(kind, actionName) {
    if (kind === "call") {
      return { kind: "call", description: "", call: actionName || "", args: {} };
    }
    if (kind === "select") {
      return { kind: "select", description: "", select: { from: "${inputs.items}" }, bind: "items" };
    }
    if (kind === "if") {
      return { kind: "if", description: "", if: "${true}", then: [] };
    }
    if (kind === "foreach") {
      return { kind: "foreach", description: "", foreach: "${[]}", as: "item", max_iterations: 100, steps: [] };
    }
    if (kind === "parallel") {
      return { kind: "parallel", description: "", parallel: { branches: [[]] } };
    }
    if (kind === "call_flow") {
      return { kind: "call_flow", description: "", call_flow: "" };
    }
    if (kind === "wait") {
      return { kind: "wait", description: "", wait: { call: "", args: {}, bind: "value", until: "${value != null}", timeout_s: 10 } };
    }
    if (kind === "let") {
      return { kind: "let", description: "", let: "value", value: "${null}" };
    }
    if (kind === "expect") {
      return { kind: "expect", description: "", expect: { checks: [{ value: "${true}", eq: true, message: "" }] } };
    }
    if (kind === "await") {
      return { kind: "await", description: "", await: { event: "event.name", timeout_s: 10, bind: "event" } };
    }
    return { kind: kind, description: "" };
  }

  function renderHeader() {
    if (!state.schema) {
      return null;
    }
    var doc = state.doc;
    var run = doc.run && typeof doc.run === "object" ? doc.run : {};
    var card = el("div", { className: "ed-card" }, [
      el("div", { className: "ed-card-head" }, [
        el("strong", { text: doc.id || "" }),
        el("span", { className: "ed-status", text: state.path || "" }),
      ]),
      el("div", { className: "ed-grid" }, [
        localizedField("title", doc, "title"),
        localizedField("description", doc, "description"),
        textField("tags (comma separated)", (doc.tags || []).join(", "), function (value) {
          var tags = value.split(",").map(function (item) { return item.trim(); }).filter(Boolean);
          setOrDelete(doc, "tags", tags.length ? tags : undefined);
        }),
        textField("run.provider", run.provider, function (value) {
          if (!doc.run) {
            doc.run = {};
          }
          setOrDelete(doc.run, "provider", value);
        }),
        numberField("run.timeout_s", run.timeout_s, function (value) {
          if (!doc.run) {
            doc.run = {};
          }
          setOrDelete(doc.run, "timeout_s", value);
        }),
      ]),
      jsonField("run.target", run.target, function (value) {
        if (!doc.run) {
          doc.run = {};
        }
        setOrDelete(doc.run, "target", value);
      }, { rows: 3 }),
    ]);
    return card;
  }

  function render() {
    var root = document.getElementById("editor-root");
    root.textContent = "";
    if (!state.doc) {
      root.appendChild(el("div", { className: "ed-status", text: "Select a Flow to edit." }));
      return;
    }
    var header = renderHeader();
    if (header) {
      root.appendChild(header);
    }
    var steps = Array.isArray(state.doc.steps) ? state.doc.steps : [];
    if (!Array.isArray(state.doc.steps)) {
      state.doc.steps = [];
      steps = state.doc.steps;
    }
    steps.forEach(function (step, index) {
      root.appendChild(stepCard(step, index, steps.length));
    });
    var kindSelect = el("select");
    state.schema.kinds.forEach(function (kind) {
      kindSelect.appendChild(el("option", { value: kind, text: kind }));
    });
    var actionSelect = el("select");
    actionSelect.appendChild(el("option", { value: "", text: "(action for call)" }));
    Object.keys(state.actions).sort().forEach(function (name) {
      actionSelect.appendChild(el("option", { value: name, text: name }));
    });
    var addBtn = el("button", { type: "button", text: "Add step" });
    addBtn.addEventListener("click", function () {
      var kind = kindSelect.value;
      var step = defaultStep(kind, actionSelect.value);
      state.doc.steps.push(step);
      render();
    });
    root.appendChild(el("div", { className: "ed-add" }, [
      el("span", { text: "New step:" }),
      kindSelect,
      actionSelect,
      addBtn,
      el("span", { className: "ed-status", text: "Nested branch/body steps are edited as JSON in this prototype." }),
    ]));
  }

  function loadFlow(flowId) {
    if (!flowId) {
      return;
    }
    status("Loading " + flowId + "…");
    showDiagnostics([]);
    fetch("/api/flows/" + encodeURIComponent(flowId) + "/document")
      .then(function (response) {
        return response.json().then(function (body) {
          return { ok: response.ok, body: body };
        });
      })
      .then(function (result) {
        if (!result.ok) {
          status(result.body.error || "cannot load Flow", "error");
          return;
        }
        state.doc = result.body.document;
        state.path = result.body.path;
        state.editable = result.body.editable === true;
        document.getElementById("save-btn").disabled = !state.editable;
        render();
        status(state.editable ? "Editing " + state.path : "Read-only source (" + result.body.format + "); only *.flow.json can be saved here.", state.editable ? "" : "error");
      })
      .catch(function (error) {
        status("Failed to load Flow: " + error, "error");
      });
  }

  function save() {
    if (!state.doc || !state.flowId) {
      return;
    }
    if (document.querySelector(".ed-field.invalid")) {
      status("Some JSON fields are invalid; fix them before saving.", "error");
      return;
    }
    document.getElementById("save-btn").disabled = true;
    status("Saving…");
    fetch("/api/flows/" + encodeURIComponent(state.flowId) + "/document", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ document: state.doc }),
    })
      .then(function (response) {
        return response.json().then(function (body) {
          return { status: response.status, body: body };
        });
      })
      .then(function (result) {
        document.getElementById("save-btn").disabled = !state.editable;
        if (result.body.ok) {
          state.doc = result.body.document;
          state.path = result.body.path || state.path;
          showDiagnostics([]);
          render();
          status("Saved " + state.path, "ok");
        } else {
          showDiagnostics(result.body.diagnostics || []);
          status(result.body.error || "Lint rejected the Flow; nothing was written.", "error");
        }
      })
      .catch(function (error) {
        document.getElementById("save-btn").disabled = false;
        status("Save failed: " + error, "error");
      });
  }

  function init() {
    var select = document.getElementById("flow-select");
    document.getElementById("save-btn").addEventListener("click", save);
    document.getElementById("reload-btn").addEventListener("click", function () {
      loadFlow(state.flowId);
    });
    select.addEventListener("change", function () {
      state.flowId = select.value;
      loadFlow(select.value);
    });
    Promise.all([
      fetch("/api/editor/schema").then(function (response) { return response.json(); }),
      fetch("/api/flows").then(function (response) { return response.json(); }),
    ])
      .then(function (results) {
        state.schema = results[0];
        state.schema.kinds = state.schema.kinds || [];
        (state.schema.actions || []).forEach(function (action) {
          state.actions[action.name] = action;
        });
        state.flows = results[1].flows || [];
        state.flows.forEach(function (flow) {
          select.appendChild(el("option", { value: flow.id, text: flow.id + (flow.runnable ? "" : " (reusable)") }));
        });
        if (state.flows.length) {
          state.flowId = state.flows[0].id;
          select.value = state.flowId;
          loadFlow(state.flowId);
        } else {
          status("No Flows found under the workspace roots.", "error");
        }
      })
      .catch(function (error) {
        status("Failed to load editor metadata: " + error, "error");
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
