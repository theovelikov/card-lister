import { ExternalLink } from "lucide-react";

const INSTRUCTIONS = [
  { os: "macOS", detail: "Install Homebrew from brew.sh, then run in Terminal:", command: "brew install tesseract" },
  {
    os: "Windows",
    detail: "Download and run the installer from UB Mannheim, keeping the default install folder.",
    link: "https://github.com/UB-Mannheim/tesseract/wiki",
  },
  { os: "Linux", detail: "Run in a terminal:", command: "sudo apt install tesseract-ocr" },
];

export function TesseractHelp() {
  return (
    <div className="grid gap-2 sm:grid-cols-3">
      {INSTRUCTIONS.map((item) => (
        <div key={item.os} className="rounded-lg border border-border bg-inset p-3">
          <p className="text-sm font-semibold text-content-primary">{item.os}</p>
          <p className="mt-1 text-xs leading-relaxed text-content-muted">{item.detail}</p>
          {item.command && (
            <code className="mt-2 block select-all rounded bg-elevated px-2 py-1.5 font-mono text-[11px] text-content-primary">
              {item.command}
            </code>
          )}
          {item.link && (
            <a
              href={item.link}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline"
            >
              Get the Windows installer <ExternalLink size={11} />
            </a>
          )}
        </div>
      ))}
    </div>
  );
}
