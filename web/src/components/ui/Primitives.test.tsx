import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "./accordion";
import { MotionRoot, QuietReveal } from "./motion";
import { SortableDragHandle, SortableItem, SortableList } from "./sortable";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./tabs";

describe("UI primitive wrappers", () => {
  it("Accordion toggles via click and keyboard and renders summary slot", async () => {
    const user = userEvent.setup();
    render(
      <Accordion type="single" collapsible>
        <AccordionItem value="more">
          <AccordionTrigger summary="2 overrides">More options</AccordionTrigger>
          <AccordionContent>Hidden body</AccordionContent>
        </AccordionItem>
      </Accordion>,
    );

    const trigger = screen.getByRole("button", { name: /More options/i });
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText("2 overrides")).toBeTruthy();

    await user.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Hidden body")).toBeTruthy();

    trigger.focus();
    await user.keyboard("{Enter}");
    expect(trigger.getAttribute("aria-expanded")).toBe("false");

    await user.keyboard(" ");
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
  });

  it("Tabs support roving keyboard focus and aria-selected updates", async () => {
    const user = userEvent.setup();
    render(
      <Tabs defaultValue="one">
        <TabsList aria-label="Sample tabs">
          <TabsTrigger value="one">One</TabsTrigger>
          <TabsTrigger value="two">Two</TabsTrigger>
          <TabsTrigger value="three">Three</TabsTrigger>
        </TabsList>
        <TabsContent value="one">Panel one</TabsContent>
        <TabsContent value="two">Panel two</TabsContent>
        <TabsContent value="three">Panel three</TabsContent>
      </Tabs>,
    );

    const tabOne = screen.getByRole("tab", { name: "One" });
    const tabTwo = screen.getByRole("tab", { name: "Two" });
    const tabThree = screen.getByRole("tab", { name: "Three" });

    expect(tabOne.getAttribute("aria-selected")).toBe("true");
    tabOne.focus();

    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(tabTwo);
    expect(tabTwo.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByText("Panel two")).toBeTruthy();

    await user.keyboard("{End}");
    expect(document.activeElement).toBe(tabThree);
    expect(tabThree.getAttribute("aria-selected")).toBe("true");

    await user.keyboard("{Home}");
    expect(document.activeElement).toBe(tabOne);
    expect(tabOne.getAttribute("aria-selected")).toBe("true");

    await user.keyboard("{ArrowLeft}");
    expect(document.activeElement).toBe(tabThree);
  });

  it("SortableList renders focusable drag handles with sortable role description", () => {
    const items = [
      { id: "a", label: "Step A" },
      { id: "b", label: "Step B" },
    ];
    render(
      <SortableList items={items} getId={(item) => item.id} onReorder={() => {}}>
        <ol>
          {items.map((item, i) => (
            <SortableItem key={item.id} id={item.id}>
              <SortableDragHandle label={`Reorder step ${i + 1}`}>
                <span>::</span>
              </SortableDragHandle>
              <span>{item.label}</span>
            </SortableItem>
          ))}
        </ol>
      </SortableList>,
    );

    const handle = screen.getByRole("button", { name: "Reorder step 1" });
    expect(handle.getAttribute("aria-roledescription")).toBe("sortable");
    expect(handle.tabIndex).toBe(0);
  });

  it("MotionRoot renders QuietReveal children cleanly under jsdom", () => {
    render(
      <MotionRoot>
        <QuietReveal>
          <span>Motion child</span>
        </QuietReveal>
      </MotionRoot>,
    );
    expect(screen.getByText("Motion child")).toBeTruthy();
  });
});
