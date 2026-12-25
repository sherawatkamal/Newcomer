import { parseTrace } from "../lib/trace";
import file from "./sample-investigation.json";

export const sampleTrace = parseTrace(file);
