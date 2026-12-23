import type { TSESLint, TSESTree } from "@typescript-eslint/utils";

export interface Word {
  /** Matched against each piece of operator-visible text. */
  word: RegExp;
  message: string;
}

/** Props and object keys whose strings reach the screen, in JSX or in the options of a
 *  toast, a confirmation or a data table. */
const VISIBLE_KEY =
  /^(aria-(label|description|placeholder|roledescription)|alt|label|title|subtitle|heading|placeholder|description|hint|message|detail|note|caption|summary|noun|word|readout|spoken|action|error|success|failure|body|text|tooltip|reason|\w+(Label|Title|Message|Hint|Text|Detail|Description|Placeholder|Reason))$/;

type Report = (node: TSESTree.Node, text: string) => void;

/** Reports each string `node` can evaluate to. A call's arguments count only as sentences,
 *  since a lone word there may be an id. */
export function readText(
  node: TSESTree.Node | null,
  report: Report,
  inCall = false,
): void {
  const read = (child: TSESTree.Node | null) => readText(child, report, inCall);
  switch (node?.type) {
    case "Literal":
      if (typeof node.value === "string" && (!inCall || /\s/.test(node.value)))
        report(node, node.value);
      break;
    case "TemplateLiteral":
      report(node, node.quasis.map((q) => q.value.cooked ?? "").join("…"));
      node.expressions.forEach(read);
      break;
    case "ConditionalExpression":
      read(node.consequent);
      read(node.alternate);
      break;
    case "LogicalExpression":
    case "BinaryExpression":
      if (node.type === "LogicalExpression" || node.operator === "+") {
        read(node.left);
        read(node.right);
      }
      break;
    case "ArrowFunctionExpression":
      read(node.body);
      break;
    case "CallExpression":
      for (const arg of node.arguments)
        if (arg.type !== "ArrowFunctionExpression") readText(arg, report, true);
      break;
    case "JSXExpressionContainer":
      read(node.expression);
      break;
  }
}

export const vocabulary: TSESLint.RuleModule<"word", [Word[]]> = {
  meta: {
    type: "problem",
    docs: { description: "Text the operator sees uses the product's words." },
    messages: { word: "{{message}}" },
    schema: [{ type: "array" }],
    defaultOptions: [[]],
  },
  create(context) {
    const [words] = context.options;
    const seen = new Set<string>();
    const report: Report = (node, text) => {
      for (const { word, message } of words) {
        const key = `${node.range[0]} ${message}`;
        if (!word.test(text) || seen.has(key)) continue;
        seen.add(key);
        context.report({ node, messageId: "word", data: { message } });
      }
    };
    return {
      JSXText: (node) => report(node, node.value),
      "JSXElement > JSXExpressionContainer, JSXFragment > JSXExpressionContainer":
        (node: TSESTree.JSXExpressionContainer) => readText(node, report),
      JSXAttribute(node) {
        if (VISIBLE_KEY.test(String(node.name.name)))
          readText(node.value, report);
      },
      Property(node) {
        const { key } = node;
        const name = key.type === "Identifier" ? key.name : undefined;
        if (name && !node.computed && VISIBLE_KEY.test(name))
          readText(node.value, report);
      },
      "CallExpression[callee.object.name='toast']": (
        node: TSESTree.CallExpression,
      ) => readText(node.arguments[0] ?? null, report),
      "CallExpression[callee.name=/^(toast|confirm)[A-Z]/]": (
        node: TSESTree.CallExpression,
      ) => readText(node, report),
      "CallExpression[callee.name='plural']": (node: TSESTree.CallExpression) =>
        node.arguments.slice(1).forEach((arg) => readText(arg, report)),
      "VariableDeclarator[id.name=/(^|_)(HINT|LABEL)$/]": (
        node: TSESTree.VariableDeclarator,
      ) => readText(node.init, report),
      ":matches(FunctionDeclaration[id.name=/(Label|Hint)$/], VariableDeclarator[id.name=/(Label|Hint)$/] > :function) ReturnStatement":
        (node: TSESTree.ReturnStatement) => readText(node.argument, report),
      "VariableDeclarator[id.name=/(Label|Hint)$/] > ArrowFunctionExpression": (
        node: TSESTree.ArrowFunctionExpression,
      ) => readText(node.body, report),
    };
  },
};
