import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirmThen,
  EmptyState,
  errorText,
  Input,
  ListRow,
  PathInput,
  Resource,
  Row,
  Stack,
  Text,
  toast,
  useUnsavedGuard,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { createDraft } from "~/lib/createDraft";
import { usePathPicker } from "~/lib/hostPicker";
import {
  activeProjectId,
  createProject,
  deleteProject,
  setActiveProject,
  useProjects,
} from "~/lib/stores/projects";
import { RepoStatus } from "../components/RepoStatus";
import { DELETE_PROJECT_DETAIL } from "../model";

/** The projects library: add a folder, switch between projects, delete one. */
export function ProjectsScreen(): JSX.Element {
  const projects = useProjects();
  const picker = usePathPicker();

  const name = createDraft(() => "");
  const path = createDraft(() => "");
  const [adding, setAdding] = createSignal(false);
  useUnsavedGuard(() => name.dirty() || path.dirty());

  const add = async (): Promise<void> => {
    const sent = { name: name.value(), path: path.value() };
    if (!sent.path.trim()) return;
    setAdding(true);
    try {
      const created = await createProject(sent.name.trim(), sent.path.trim());
      name.keep("", sent.name);
      path.keep("", sent.path);
      toast.success(`Added ${created.name}`);
    } catch (err) {
      toast.error(`Couldn't add the project: ${errorText(err)}`);
    } finally {
      setAdding(false);
    }
  };

  const remove = (id: string, label: string) =>
    confirmThen({
      title: `Delete ${label}?`,
      detail: DELETE_PROJECT_DETAIL,
      confirmLabel: "Delete",
      tone: "alert",
      run: () => deleteProject(id),
      success: `Deleted ${label}`,
      failure: (err) => `Couldn't delete ${label}: ${errorText(err)}`,
    });

  const activate = (id: string): void => {
    void setActiveProject(id).catch((err: unknown) => {
      toast.error(`Couldn't switch project: ${errorText(err)}`);
    });
  };

  return (
    <Stack gap={6}>
      <SettingsPageHeader section="projects" />

      <Stack gap={3}>
        <Text variant="label" tone="dim">
          Add a project
        </Text>
        <PathInput
          label="Folder"
          value={path.value()}
          onChange={path.set}
          onBrowse={
            picker()
              ? () =>
                  picker()!({
                    mode: "directory",
                    title: "Choose a project folder",
                  })
              : undefined
          }
          hint="An absolute path on this machine."
        />
        <Input
          label="Name"
          value={name.value()}
          onInput={(e) => name.set(e.currentTarget.value)}
          placeholder="Defaults to the folder name"
        />
        <Row gap={2}>
          <Button
            variant="primary"
            onClick={() => void add()}
            disabled={adding() || !path.dirty()}
            disabledReason={path.dirty() ? undefined : "Enter a folder first"}
          >
            {adding() ? "Adding…" : "Add project"}
          </Button>
        </Row>
      </Stack>

      <Resource
        data={projects}
        isEmpty={(d) => !d || d.projects.length === 0}
        empty={
          <EmptyState
            message="No projects"
            hint="Add a folder above to scope your work by project."
          />
        }
      >
        {(data) => (
          <Stack gap={2}>
            <Text variant="label" tone="dim">
              Your projects
            </Text>
            <For each={data()?.projects}>
              {(project) => (
                <ListRow
                  label={project.name}
                  description={project.rootPath}
                  selected={project.id === activeProjectId()}
                  right={
                    <Row gap={3} class="items-center">
                      <RepoStatus repo={project.repo} />
                      <Show when={project.id !== activeProjectId()}>
                        <Button size="sm" onClick={() => activate(project.id)}>
                          Open
                        </Button>
                      </Show>
                      <Button
                        size="sm"
                        variant="danger"
                        onClick={() => void remove(project.id, project.name)}
                      >
                        Delete
                      </Button>
                    </Row>
                  }
                />
              )}
            </For>
          </Stack>
        )}
      </Resource>
    </Stack>
  );
}
