import { execSync } from "node:child_process";
import { cpSync, rmSync } from "node:fs";

import { APP, siteDir, type Variant } from "./site";

const CLIENT_ID: Record<Variant, string> = { open: "", signin: "e2e-client" };

/** The tests run on the real static export. Sign-in is a build setting, hence two builds. */
export default function build() {
  for (const variant of Object.keys(CLIENT_ID) as Variant[]) {
    execSync("npm run build", {
      stdio: ["ignore", "ignore", "inherit"],
      env: {
        ...process.env,
        NEXT_PUBLIC_API_URL: APP,
        NEXT_PUBLIC_GOOGLE_CLIENT_ID: CLIENT_ID[variant],
        NEXT_PUBLIC_SHOW_TRACES: "true",
        NEXT_PUBLIC_MAX_UPLOAD_MB: "1",
      },
    });
    rmSync(siteDir(variant), { recursive: true, force: true });
    cpSync("out", siteDir(variant), { recursive: true });
  }
}
