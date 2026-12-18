import {
  ArrowRight,
  Camera,
  Check,
  DollarSign,
  HardDrive,
  Languages,
  Layers,
  Package,
  Search,
  ShoppingCart,
  Sparkles,
} from "lucide-react";
import { Link } from "react-router-dom";

const STEPS = [
  {
    icon: Camera,
    title: "Scan",
    description: "Take photos of your Pokemon cards or upload images in bulk",
  },
  {
    icon: Search,
    title: "Identify",
    description: "AI instantly identifies each card with set, number, and rarity",
  },
  {
    icon: ShoppingCart,
    title: "List",
    description: "Publish directly to eBay with auto-generated titles and pricing",
  },
];

const FEATURES = [
  {
    icon: Sparkles,
    title: "AI Identification",
    description: "Advanced OCR and image recognition identifies cards from photos",
  },
  {
    icon: DollarSign,
    title: "Auto-Pricing",
    description: "Real-time pricing data from TCGPlayer market prices",
  },
  {
    icon: Package,
    title: "eBay Direct Publish",
    description: "Create eBay listings with one click, no CSV export needed",
  },
  {
    icon: Languages,
    title: "EN + JP + CN Support",
    description: "Identify English, Japanese, and Chinese Pokemon cards",
  },
  {
    icon: Layers,
    title: "Bulk Processing",
    description: "Upload and process dozens of cards at once",
  },
  {
    icon: HardDrive,
    title: "Cloud Storage",
    description: "All your sessions and card data stored securely in the cloud",
  },
];

const PLAN_FEATURES = [
  "Unlimited card scans",
  "AI-powered identification",
  "TCGPlayer auto-pricing",
  "Direct eBay publishing",
  "English + Japanese + Chinese cards",
  "Cloud session storage",
];

export default function LandingPage() {
  return (
    <div className="min-h-dvh bg-page">
      {/* Navbar */}
      <nav className="border-b border-border/50 bg-surface/80 backdrop-blur-lg">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-4">
          <div className="flex items-center gap-3">
            <img src="/logo.svg" alt="Logo" className="h-8 w-8 rounded-lg object-cover" />
            <span className="text-sm font-semibold text-content-primary">Card Lister</span>
          </div>
          <Link to="/login" className="btn-secondary text-xs">
            Sign in
          </Link>
        </div>
      </nav>

      {/* Hero */}
      <section className="relative overflow-hidden">
        <div className="absolute inset-0 bg-gradient-to-b from-accent/[0.04] to-transparent" />
        <div className="relative mx-auto max-w-3xl px-6 pb-20 pt-24 text-center">
          <h1 className="text-4xl font-bold leading-tight tracking-tight text-content-primary sm:text-5xl">
            Identify and List Pokemon Cards{" "}
            <span className="bg-gradient-to-r from-accent to-accent-secondary bg-clip-text text-transparent">
              in Seconds
            </span>
          </h1>
          <p className="mx-auto mt-5 max-w-xl text-lg text-content-secondary">
            Scan your cards, auto-identify with AI, and publish to eBay with one click. The fastest way to turn your
            collection into listings.
          </p>
          <div className="mt-8">
            <Link to="/login" className="btn-primary px-6 py-3 text-base">
              Get Started
              <ArrowRight size={18} />
            </Link>
          </div>
        </div>
      </section>

      {/* How It Works */}
      <section className="border-t border-border/30 bg-surface/30 py-20">
        <div className="mx-auto max-w-4xl px-6">
          <h2 className="text-center text-2xl font-bold text-content-primary">How It Works</h2>
          <p className="mt-2 text-center text-sm text-content-muted">Three simple steps from card to listing</p>
          <div className="mt-12 grid grid-cols-1 gap-8 sm:grid-cols-3">
            {STEPS.map(({ icon: Icon, title, description }, i) => (
              <div key={title} className="flex flex-col items-center text-center">
                <div className="relative">
                  <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-accent/15 to-accent-secondary/15">
                    <Icon size={24} className="text-accent" />
                  </div>
                  <span className="absolute -right-1 -top-1 flex h-5 w-5 items-center justify-center rounded-full bg-accent text-[10px] font-bold text-white">
                    {i + 1}
                  </span>
                </div>
                <h3 className="mt-4 text-base font-semibold text-content-primary">{title}</h3>
                <p className="mt-1.5 text-sm text-content-secondary">{description}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Features */}
      <section className="py-20">
        <div className="mx-auto max-w-4xl px-6">
          <h2 className="text-center text-2xl font-bold text-content-primary">Everything You Need</h2>
          <p className="mt-2 text-center text-sm text-content-muted">Built for serious Pokemon card sellers</p>
          <div className="mt-12 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map(({ icon: Icon, title, description }) => (
              <div key={title} className="card-panel flex flex-col gap-3 transition-colors hover:border-accent/15">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent/10">
                  <Icon size={20} className="text-accent" />
                </div>
                <h3 className="text-sm font-semibold text-content-primary">{title}</h3>
                <p className="text-xs leading-relaxed text-content-secondary">{description}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Pricing */}
      <section className="border-t border-border/30 bg-surface/30 py-20">
        <div className="mx-auto max-w-md px-6">
          <h2 className="text-center text-2xl font-bold text-content-primary">Simple Pricing</h2>
          <p className="mt-2 text-center text-sm text-content-muted">One plan, everything included</p>
          <div className="card-panel mt-10 text-center">
            <div className="flex items-baseline justify-center gap-1">
              <span className="text-4xl font-bold text-content-primary">$10</span>
              <span className="text-sm text-content-muted">/month</span>
            </div>
            <span className="mt-2 inline-block rounded-full bg-success/10 px-3 py-1 text-xs font-medium text-success">
              7-day free trial
            </span>
            <ul className="mt-6 space-y-2.5 text-left">
              {PLAN_FEATURES.map((feature) => (
                <li key={feature} className="flex items-center gap-2.5">
                  <Check size={15} className="flex-shrink-0 text-success" />
                  <span className="text-sm text-content-secondary">{feature}</span>
                </li>
              ))}
            </ul>
            <Link to="/login" className="btn-primary mt-8 w-full justify-center py-2.5 text-base">
              Get Started
              <ArrowRight size={18} />
            </Link>
          </div>
        </div>
      </section>

      {/* Footer */}
      <footer className="border-t border-border/30 py-8">
        <div className="mx-auto max-w-5xl px-6">
          <div className="flex items-center justify-center gap-2 text-xs text-content-muted">
            <img src="/logo.svg" alt="" className="h-4 w-4 rounded object-cover" />
            <span>Card Lister</span>
          </div>
        </div>
      </footer>
    </div>
  );
}
