/** The page `overlays.smoke.test.ts` drives: the real overlays, guard and strip, with
 *  everything they report written to `window.probeLog`. */

import "../../../app.css";
import { createSignal, flush, Loading } from "solid-js";
import { render, type JSX } from "@solidjs/web";
import {
  createRouter,
  useLocation,
  useNavigate,
  useSearchParams,
} from "@solidjs/router";
import { captureSolidDiagnostics } from "~/devDiagnostics";
import { useKeymap } from "~/lib/keymap";
import {
  Button,
  Combobox,
  confirm,
  ConfirmHost,
  DiffBar,
  EditorShell,
  FramedOverlay,
  Menu,
  Modal,
  RailRow,
  SavingFields,
  Select,
  StatusBar,
  StatusCell,
  Text,
} from "~/ui";
import { useUnsavedGuard } from "../../useUnsavedGuard";

declare global {
  interface Window {
    probeLog: string[];
    probe: {
      pageDirty: (on: boolean) => void;
      paneDirty: (on: boolean) => void;
      modal: (open: boolean, dirty?: boolean, dismissible?: boolean) => void;
      go: (to: string) => void;
      /** Asks a destructive question over whatever is open. */
      ask: () => void;
      /** What that question names may no longer be shown. */
      lapse: () => void;
      /** Holds the modal's first field while a save runs. */
      saving: (on: boolean) => void;
    };
  }
}

captureSolidDiagnostics();
window.probeLog = [];
const log = (entry: string): void => void window.probeLog.push(entry);

const [pageDirty, setPageDirty] = createSignal(false);
const [paneDirty, setPaneDirty] = createSignal(false);
const [standing, setStanding] = createSignal(true);
const [saving, setSaving] = createSignal(false);
const [modal, setModal] = createSignal({
  open: false,
  dirty: false,
  dismissible: true,
});

function Pane(): JSX.Element {
  useUnsavedGuard(paneDirty);
  return (
    <div class="p-4">
      <input id="pane-field" />
      <Select
        aria-label="Level"
        options={[
          { value: "a", label: "Alpha" },
          { value: "b", label: "Beta" },
        ]}
        value="a"
      />
      <Button
        id="pane-delete"
        onClick={() => {
          void confirm({
            title: "Delete it?",
            confirmLabel: "Delete",
            tone: "alert",
          }).then((yes) => log(`delete:${yes}`));
        }}
      >
        Delete
      </Button>
      <Button
        id="pane-restart"
        onClick={() => {
          void confirm({
            title: "Restart it?",
            confirmLabel: "Restart",
          }).then((yes) => log(`restart:${yes}`));
        }}
      >
        Restart
      </Button>
    </div>
  );
}

const MODELS = [
  {
    label: "Local",
    options: [
      { value: "m", label: "a-model-id-that-runs-to-forty-characters-x" },
    ],
  },
];

function Strip(props: { id: string; width: number }): JSX.Element {
  return (
    <div id={props.id} style={{ width: `${props.width}px` }}>
      <StatusBar
        variant="recede"
        nowrap
        start={
          <>
            <div class="flex max-w-56 min-w-0 items-center">
              <Combobox cell class="min-w-0" groups={MODELS} value="m" />
            </div>
            <Select
              cell
              options={[{ value: "a", label: "Ask before leaving" }]}
              value="a"
            />
            <div class="flex min-w-0 items-stretch">
              <StatusCell onClick={() => undefined}>Medium effort</StatusCell>
              <StatusCell>talos</StatusCell>
            </div>
          </>
        }
        end={
          <>
            <StatusCell>tasks 1/3</StatusCell>
            <StatusCell>stats</StatusCell>
            <button type="button" class="heph-send">
              Queue
            </button>
            <button type="button" class="heph-send">
              Stop
            </button>
          </>
        }
      />
    </div>
  );
}

function Page(): JSX.Element {
  const [, setParams] = useSearchParams();
  // Not the params proxy, which makes its memo on first read and so reports
  // RUN_WITH_ANCESTOR_OWNER from whichever computation reads it.
  const location = useLocation();
  const navigate = useNavigate();
  window.probe = {
    pageDirty: (on) => {
      setPageDirty(on);
      flush();
    },
    paneDirty: (on) => {
      setPaneDirty(on);
      flush();
    },
    modal: (open, dirty = false, dismissible = true) => {
      setModal({ open, dirty, dismissible });
      flush();
    },
    go: (to) => navigate(to),
    ask: () => {
      void confirm({
        title: "Sure?",
        confirmLabel: "Yes",
        tone: "alert",
        during: standing,
      }).then((yes) => log(`asked:${yes}`));
    },
    lapse: () => {
      setStanding(false);
      flush();
    },
    saving: (on) => {
      setSaving(on);
      flush();
    },
  };
  useKeymap(() => [
    { combo: "escape", run: () => log("page-escape") },
    { combo: "?", run: () => log("page-key") },
    {
      combo: "mod+b",
      surface: () => document.getElementById("modal-done"),
      run: () => log("dialog-key"),
    },
  ]);
  const closeModal = () => {
    log("modal-closed");
    setModal((m) => ({ ...m, open: false }));
  };

  return (
    <div class="p-4">
      <Button
        id="open-settings"
        onClick={() => setParams({ settings: "models" })}
      >
        Settings
      </Button>
      <Menu
        trigger={<span id="menu-trigger">Menu</span>}
        items={[
          {
            label: "Open the dialog",
            onSelect: () =>
              setModal({ open: true, dirty: false, dismissible: true }),
          },
        ]}
      />
      <Button
        id="why"
        disabled
        disabledReason="Pick a model first."
        onClick={() => log("why-pressed")}
      >
        Send
      </Button>
      <Combobox
        aria-label="Nothing to pick"
        groups={[]}
        emptyHint="No models."
        emptyAction={{ label: "Add one", onClick: () => log("add-one") }}
        onOpen={() => log(`opened:${pageDirty()}`)}
      />
      <div id="stacked" class="w-40">
        <Text class="truncate">A subject line that is far too long to fit</Text>
        <Text truncate>A preview line that is far too long to fit as well</Text>
      </div>
      <div id="rail" class="w-52">
        <RailRow
          title="A thread title that is long enough to truncate"
          readout="A READOUT THAT IS MUCH LONGER THAN IT SHOULD BE"
          onOpen={() => undefined}
        />
      </div>
      <div id="diffs" class="flex w-80 flex-col items-end">
        <Button id="diff-button">
          Changes
          <DiffBar added={264} removed={18} />
        </Button>
        <DiffBar added={1} removed={2000} />
        <DiffBar added={121} removed={0} />
        <DiffBar added={0} removed={0} />
      </div>
      <Strip id="strip-wide" width={720} />
      <Strip id="strip-tight" width={560} />

      <EditorShell
        title="Editor"
        backLabel="Back"
        onBack={() => {
          log("back");
          navigate("/elsewhere");
        }}
        dirty={pageDirty()}
      >
        <textarea />
      </EditorShell>

      <FramedOverlay
        open={location.search.includes("settings=")}
        dirty={false}
        onClose={() => setParams({ settings: undefined })}
        class="max-w-xl"
      >
        <Pane />
      </FramedOverlay>

      <Modal
        open={modal().open}
        dirty={modal().dirty}
        dismissible={modal().dismissible}
        onClose={closeModal}
        onSubmit={() => log("submit")}
        title="A form"
        footer={<Button id="modal-done">Done</Button>}
      >
        <SavingFields saving={saving()}>
          <input id="modal-name" autofocus />
        </SavingFields>
        <textarea id="modal-notes" />
      </Modal>
    </div>
  );
}

const Router = createRouter({
  routes: [
    { path: "/", component: Page },
    { path: "/elsewhere", component: () => <p id="elsewhere">Elsewhere</p> },
  ],
});

render(
  () => (
    <Router>
      {(props) => (
        <>
          <Loading>{props.children}</Loading>
          <ConfirmHost />
        </>
      )}
    </Router>
  ),
  document.getElementById("app")!,
);
