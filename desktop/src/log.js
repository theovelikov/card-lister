const fs = require("node:fs");
const path = require("node:path");

const MAX_BYTES = 5 * 1024 * 1024;

class RotatingLog {
  constructor(file) {
    this.file = file;
    fs.mkdirSync(path.dirname(file), { recursive: true });
    this.open();
  }

  open() {
    let size = 0;
    try {
      size = fs.statSync(this.file).size;
    } catch {
      size = 0;
    }
    if (size >= MAX_BYTES) {
      fs.renameSync(this.file, `${this.file}.1`);
      size = 0;
    }
    this.size = size;
    this.fd = fs.openSync(this.file, "a");
  }

  write(chunk) {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk));
    fs.writeSync(this.fd, buf);
    this.size += buf.length;
    if (this.size >= MAX_BYTES) {
      fs.closeSync(this.fd);
      this.open();
    }
  }

  line(message) {
    this.write(`${new Date().toISOString()} [desktop] ${message}\n`);
  }
}

module.exports = { RotatingLog };
