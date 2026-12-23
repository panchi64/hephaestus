import type { TSESLint, TSESTree } from "@typescript-eslint/utils";
import { readText } from "./vocabulary.ts";

/** `Text` variants set in mono, the console's voice (design §2). */
const MONO = /^(title|label|micro|plate|meta|code)$/;

/** Fields that hold a sentence, wherever they come from. */
const SENTENCE_FIELD = /^(description|purpose|hint|note|reason)$/;

/** Six words or more, or closed by a full stop. */
const isSentence = (text: string): boolean => {
  const words = text.split(/\s+/).filter((word) => /\p{L}/u.test(word));
  return words.length >= 6 || (words.length > 1 && /[^.]\.$/.test(text.trim()));
};

const literalOf = (
  attribute: TSESTree.JSXAttribute | undefined,
): string | undefined =>
  attribute?.value?.type === "Literal" &&
  typeof attribute.value.value === "string"
    ? attribute.value.value
    : undefined;

export const voice: TSESLint.RuleModule<"sentence", []> = {
  meta: {
    type: "problem",
    docs: { description: "A sentence is read, so it is set in sans." },
    messages: {
      sentence:
        "A sentence inside a mono `Text`. Use `caption` or `body`; mono is for controls, legends, states and values.",
    },
    schema: [],
    defaultOptions: [],
  },
  create(context) {
    const report = (node: TSESTree.Node): void =>
      context.report({ node, messageId: "sentence" });
    return {
      "JSXElement[openingElement.name.name='Text']"(
        element: TSESTree.JSXElement,
      ) {
        const variant = literalOf(
          element.openingElement.attributes.find(
            (a): a is TSESTree.JSXAttribute =>
              a.type === "JSXAttribute" && a.name.name === "variant",
          ),
        );
        if (!variant || !MONO.test(variant)) return;
        for (const child of element.children) {
          if (child.type === "JSXText") {
            if (isSentence(child.value)) report(child);
            continue;
          }
          if (child.type !== "JSXExpressionContainer") continue;
          const { expression } = child;
          if (
            expression.type === "MemberExpression" &&
            expression.property.type === "Identifier" &&
            SENTENCE_FIELD.test(expression.property.name)
          )
            report(expression);
          readText(child, (node, text) => {
            if (isSentence(text)) report(node);
          });
        }
      },
    };
  },
};
