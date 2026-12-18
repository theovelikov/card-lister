const toggle = document.querySelector(".toggle")
const nav = document.querySelector("nav")

function setMenu(open) {
  toggle.setAttribute("aria-expanded", String(open))
  nav.classList.toggle("open", open)
}

toggle.hidden = false
toggle.addEventListener("click", () => setMenu(!nav.classList.contains("open")))
document.addEventListener("click", event => {
  if (!toggle.contains(event.target)) setMenu(false)
})
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && nav.classList.contains("open")) {
    setMenu(false)
    toggle.focus()
  }
})

const platform = navigator.userAgentData?.platform || navigator.userAgent
const mobile = navigator.userAgentData?.mobile || /Android|iPhone|iPad|iPod|CrOS/i.test(navigator.userAgent)
const desktop = !mobile && !(/Mac/i.test(platform) && navigator.maxTouchPoints > 1)
const primary = document.querySelector(".primary")
const options = document.querySelector(".platforms")

function selectPlatform(id, name, href) {
  primary.href = href
  primary.querySelector("span").textContent = "Download for " + name
  options.querySelector("span").textContent = "Also available for"
  options.querySelector(`a[href="#${id}"]`).hidden = true
}

if (desktop && /Mac/i.test(platform)) {
  selectPlatform("mac", "macOS", "#mac")
} else if (desktop && /Windows/i.test(platform)) {
  selectPlatform("win", "Windows", document.querySelector("#win a").href)
} else if (desktop && /Linux/i.test(platform)) {
  const system = navigator.userAgent + " " + navigator.platform
  const x64 = /x86_64|amd64/i.test(system) && !/aarch64|arm/i.test(system)
  selectPlatform("linux", "Linux", x64 ? document.querySelector("#linux a").href : "#linux")
}
