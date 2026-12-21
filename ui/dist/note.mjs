// 账号备注：一句最多 30 个字的话，只存在这台电脑上，导出时会带上。
import { t } from "./i18n.mjs";
import { h, Btn, Modal, modalTitle, api, useState } from "./core.mjs";

function NoteModal(props) {
  const [value, setValue] = useState(props.note || "");
  const [err, setErr] = useState("");
  const [working, setWorking] = useState(false);
  const send = (note) => {
    setErr("");
    setWorking(true);
    api("/note", { name: props.name, note }).then((r) => {
      setWorking(false);
      if (r && r.ok) {
        if (props.onSaved) props.onSaved(r);
      } else {
        setErr((r && r.msg) || t("notes.bad"));
      }
    });
  };
  return h(Modal, { onClose: () => { if (!working) props.onClose(); } },
    modalTitle("note", "accent", t("note.title", { name: props.name })),
    h("input", { className: "kf-input", value, maxLength: 30, "data-testid": "note-input",
      placeholder: t("note.hint"),
      onChange: (e) => setValue(e.target.value),
      onKeyDown: (e) => { if (e.key === "Enter") send(value); } }),
    h("div", { className: "kf-fine" }, t("note.hint")),
    err ? h("div", { className: "kf-err" }, err) : null,
    h("div", { className: "kf-rowend" },
      props.note
        ? h(Btn, { disabled: working, onClick: () => send(""), "data-testid": "note-clear" },
            t("note.clear"))
        : null,
      h(Btn, { disabled: working, onClick: props.onClose, "data-testid": "note-cancel" },
        t("md242")),
      h(Btn, { solid: true, disabled: working, onClick: () => send(value),
        "data-testid": "note-save" }, t("p062"))));
}

export { NoteModal };
