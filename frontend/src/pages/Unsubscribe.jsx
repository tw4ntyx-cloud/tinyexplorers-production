import React, { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { Section, Container, Eyebrow } from "../components/ui/Section";
import PageMeta from "../components/PageMeta";
import Button from "../components/ui/Button";
import api from "../lib/api";
import { BRAND } from "../data/content";

/**
 * Newsletter unsubscribe, opened from the link in a Tiny Explorers email.
 *
 * The page first checks the link (read-only), then asks for one click before
 * unsubscribing, so email scanners that open links automatically cannot
 * unsubscribe anyone. Repeat visits show a friendly "already unsubscribed".
 * The token is the only thing sent; no email address is shown or needed.
 *
 * States: checking, ready, working, done, already, invalid, error.
 */
const COPY = {
  done: {
    title: "You've been unsubscribed.",
    body: "You won't receive any more Tiny Explorers newsletter emails. Thank you for being part of our community.",
  },
  already: {
    title: "You're already unsubscribed.",
    body: "There's nothing more to do: you won't receive any more Tiny Explorers newsletter emails.",
  },
  invalid: {
    title: "This link isn't working.",
    body: "It may be incomplete or out of date. To be removed from our list, email us and we'll take care of it.",
  },
};

export default function Unsubscribe() {
  const [params] = useSearchParams();
  const token = (params.get("token") || "").trim();
  const [state, setState] = useState(token ? "checking" : "invalid");

  useEffect(() => {
    if (!token) return undefined;
    let cancelled = false;
    api
      .get("/newsletter/unsubscribe", { params: { token } })
      .then(({ data }) => {
        if (cancelled) return;
        setState(data.status === "unsubscribed" ? "already" : data.status === "subscribed" ? "ready" : "invalid");
      })
      .catch((err) => {
        if (cancelled) return;
        // 422 = malformed token; anything else = network/server problem.
        setState(err?.response?.status === 422 ? "invalid" : "ready");
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const onConfirm = async () => {
    setState("working");
    try {
      const { data } = await api.post("/newsletter/unsubscribe", { token });
      setState(data.status === "already_unsubscribed" ? "already" : data.status === "invalid" ? "invalid" : "done");
    } catch (err) {
      setState(err?.response?.status === 422 ? "invalid" : "error");
    }
  };

  const final = COPY[state];

  return (
    <Section size="xl" surface="cream" reveal={false}>
      <PageMeta title="Unsubscribe | Tiny Explorers Nursery & Preschool" description="Stop receiving Tiny Explorers newsletter emails." noindex />
      <Container size="prose">
        <Eyebrow color="orange">Newsletter</Eyebrow>
        <div aria-live="polite" data-testid={`unsubscribe-${state}`}>
          {final ? (
            <>
              <h1 className="mt-5 font-poppins text-4xl font-bold leading-[1.05] tracking-tight text-brand-ink sm:text-5xl">
                {final.title}
              </h1>
              <p className="mt-6 text-[1.04rem] leading-[1.8] text-brand-ink/75">{final.body}</p>
              <div className="mt-8 flex flex-wrap gap-3">
                {state === "invalid" ? (
                  <Button variant="primary" href={`mailto:${BRAND.email}?subject=Unsubscribe`} icon={false}>
                    Email {BRAND.email}
                  </Button>
                ) : (
                  <Button variant="primary" to="/" icon={false}>
                    Back to the website
                  </Button>
                )}
              </div>
              {state !== "invalid" && (
                <p className="mt-6 text-sm leading-relaxed text-brand-ink/70">
                  Changed your mind? You can sign up again any time with the newsletter form at the bottom of our website.
                </p>
              )}
            </>
          ) : (
            <>
              <h1 className="mt-5 font-poppins text-4xl font-bold leading-[1.05] tracking-tight text-brand-ink sm:text-5xl">
                Unsubscribe from our updates
              </h1>
              {state === "checking" ? (
                <p className="mt-6 inline-flex items-center gap-2 text-[1.04rem] text-brand-ink/75">
                  <Loader2 size={18} className="animate-spin" aria-hidden="true" /> Checking your link…
                </p>
              ) : (
                <>
                  <p className="mt-6 text-[1.04rem] leading-[1.8] text-brand-ink/75">
                    Confirm below and we'll stop sending Tiny Explorers newsletter emails to this address.
                  </p>
                  <div className="mt-8">
                    <Button variant="primary" onClick={onConfirm} disabled={state === "working"} icon={false} testId="unsubscribe-confirm">
                      {state === "working" ? "Unsubscribing…" : "Unsubscribe me"}
                    </Button>
                  </div>
                  {state === "error" && (
                    <p role="alert" className="mt-4 text-sm font-medium text-red-700">
                      Something went wrong. Please try again, or email {BRAND.email}.
                    </p>
                  )}
                </>
              )}
            </>
          )}
        </div>
      </Container>
    </Section>
  );
}
