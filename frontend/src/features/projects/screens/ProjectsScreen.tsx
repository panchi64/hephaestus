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

  const [name, setName] = createSignal("");
  const [path, setPath] = createSignal("");
  const [adding, setAdding] = createSignal(false);
  useUnsavedGuard(() => name().trim() !== "" || path().trim() !== "");

  const add = async (): Promise<void> => {
    const sent = { name: name(), path: path() };
    if (!sent.path.trim()) return;
    setAdding(true);
    try {
      const created = await createProject(sent.name.trim(), sent.path.trim());
      setName((now) => (now === sent.name ? "" : now));
      setPath((now) => (now === sent.path ? "" : now));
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
          value={path()}
          onChange={setPath}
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
          value={name()}
          onChange={setName}
          placeholder="Defaults to the folder name"
        />
        <Row gap={2}>
          <Button
            variant="primary"
            onClick={() => void add()}
            disabled={adding() || !path().trim()}
            disabledReason={path().trim() ? undefined : "Enter a folder first"}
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
