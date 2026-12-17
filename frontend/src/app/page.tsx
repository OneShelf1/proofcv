import BackendStatus from "@/components/BackendStatus";

export default function Home() {
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-8 px-6 py-24 text-center">
      <div className="flex flex-col items-center gap-3">
        <h1 className="text-4xl font-semibold tracking-tight sm:text-5xl">
          ProofCV
        </h1>
        <p className="max-w-md text-lg text-zinc-600 dark:text-zinc-400">
          Every line on every resume points to proof.
        </p>
      </div>
      <BackendStatus />
    </main>
  );
}
