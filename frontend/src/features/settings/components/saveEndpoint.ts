import type { ModelEndpoint } from "~/lib/stores/models";
import { errorText, toast } from "~/ui";
import { saveEndpointForm } from "../data";
import type { EndpointFormValues } from "./EndpointForm";

/** Saves an endpoint form and says how it went; the saved id, or null on failure. */
export async function saveEndpointWithToast(
  target: ModelEndpoint | null,
  values: EndpointFormValues,
): Promise<string | null> {
  try {
    const id = await saveEndpointForm(target, values);
    toast.success(target ? "Endpoint updated" : "Endpoint added");
    return id;
  } catch (e) {
    toast.error(`Couldn't save the endpoint. ${errorText(e)}`);
    return null;
  }
}
