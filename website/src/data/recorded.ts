/** Real runs, made by `node record.ts` from the saved investigations in docs/demos. */
import { parseTrace } from "../lib/trace";
import graphqlUploadMinimal from "./graphql-upload-minimal.json";
import humanize from "./humanize.json";
import listmonkMcp from "./listmonk-mcp.json";

export const recordedTraces = [humanize, listmonkMcp, graphqlUploadMinimal].map(parseTrace);
