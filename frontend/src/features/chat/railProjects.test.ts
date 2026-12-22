import { expect, test } from "bun:test";
import type { Project, ProjectRepo } from "~/lib/stores/projects";
import { folderStatus, projectsInScope } from "./railProjects";

const repo: ProjectRepo = {
  exists: true,
  isGitRepo: true,
  uncommittedChanges: 0,
  currentBranch: "main",
};
const project = (id: string): Project => ({
  id,
  name: id,
  rootPath: `/${id}`,
  gitInitialized: true,
  baseRef: "main",
  archived: false,
  createdAt: "",
  lastOpenedAt: "",
  repo,
});
const projects = [project("a"), project("b")];
const ids = (scope: Parameters<typeof projectsInScope>[1]): string[] =>
  projectsInScope(projects, scope).map((p) => p.id);

test("unfiled only lists no projects", () => {
  expect(ids({ all: false, activeId: null })).toEqual([]);
});

test("one project lists itself, and all lists every one", () => {
  expect(ids({ all: false, activeId: "b" })).toEqual(["b"]);
  expect(ids({ all: true, activeId: null })).toEqual(["a", "b"]);
});

test("the project a new thread is going to is listed in any scope", () => {
  expect(ids({ all: false, activeId: null, stagedId: "a" })).toEqual(["a"]);
});

test("a missing folder is told apart from one with no repository", () => {
  expect(folderStatus({ ...repo, exists: false, isGitRepo: false })).toEqual({
    kind: "missing",
  });
  expect(folderStatus({ ...repo, isGitRepo: false })).toEqual({
    kind: "not-a-repo",
  });
  expect(folderStatus({ ...repo, uncommittedChanges: 3 })).toEqual({
    kind: "uncommitted",
    changes: 3,
  });
  expect(folderStatus(repo)).toBeUndefined();
});
