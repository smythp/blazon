using System;
using System.Collections.Generic;
using Blazon;
using XRL.CharacterBuilds.Qud.UI;
using XRL.UI.Framework;

// Behavioral harness for the production ownership resolver.  It models the
// exact nested shape of Qud's True Kin caste window without Unity: a selected
// CategoryIcons root row whose ScrollChildContext proxies to the instantiated
// child FrameworkScroller populated by CategoryIconScroller.setData.
static class CasteListTest
{
    static int failures;

    sealed class Fixture
    {
        public QudSubtypeModuleCategoryWindow Window;
        public HorizontalScrollerScroller Root;
        public CategoryIcons[] Categories;
        public FrameworkScroller[] Children;

        public Fixture()
        {
            Categories = new[]
            {
                Category("Ibuls",
                    Choice("Praetorian", "A disciplined caste."),
                    Choice("Eunuch", "A courtly caste."),
                    Choice("Syzygyrior", "A martial caste."),
                    Choice("Consul", "+3 Ego. +15 cold resistance. Inspiring Presence. Proselytize.")),
                Category("Ekuemekiyye",
                    Choice("Horticulturist", "A cultivated caste."),
                    Choice("Priest of All Moons", "A devotional caste."),
                    Choice("Artifex", "A technical caste.")),
            };
            Children = new[]
            {
                Child(Categories[0]),
                Child(Categories[1]),
            };
            Root = new HorizontalScrollerScroller();
            Root.scrollContext.Active = true;
            for (int index = 0; index < Categories.Length; index++)
            {
                Root.scrollContext.data.Add(Categories[index]);
                Root.selectionClones.Add(new FrameworkUnityScrollChild
                {
                    FrameworkControl = new CategoryIconScroller
                    {
                        scroller = Children[index],
                    },
                });
                Root.scrollContext.contexts.Add(new ScrollChildContext
                {
                    proxyTo = Children[index].scrollContext,
                });
            }
            Window = new QudSubtypeModuleCategoryWindow
            {
                prefabComponent = Root,
            };
            Select(0, 0);
        }

        public void Select(int category, int choice)
        {
            Root.scrollContext.Active = true;
            Root.scrollContext.selectedPosition = category;
            for (int index = 0; index < Children.Length; index++)
            {
                Children[index].scrollContext.Active = index == category;
            }
            Children[category].scrollContext.selectedPosition = choice;
        }

        public void LeaveWindow()
        {
            Root.scrollContext.Active = false;
            foreach (FrameworkScroller child in Children)
            {
                child.scrollContext.Active = false;
            }
        }
    }

    static ChoiceWithColorIcon Choice(string title, string description)
    {
        return new ChoiceWithColorIcon
        {
            Title = title,
            Description = description,
        };
    }

    static CategoryIcons Category(string title, params ChoiceWithColorIcon[] choices)
    {
        return new CategoryIcons
        {
            Title = title,
            Choices = new List<ChoiceWithColorIcon>(choices),
        };
    }

    static FrameworkScroller Child(CategoryIcons category)
    {
        FrameworkScroller child = new FrameworkScroller();
        foreach (ChoiceWithColorIcon choice in category.Choices)
        {
            child.scrollContext.data.Add(choice);
        }
        return child;
    }

    static void Fail(string message)
    {
        failures++;
        Console.WriteLine("FAIL " + message);
    }

    static void True(string what, bool actual)
    {
        if (!actual)
        {
            Fail(what);
        }
    }

    static void Equal<T>(string what, T expected, T actual)
    {
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
        {
            Fail(what + ": expected <" + expected + ">, got <" + actual + ">");
        }
    }

    static bool Resolve(Fixture fixture, FrameworkScroller candidate,
        out CategoryIcons category, out int selected)
    {
        return BlazonCasteLists.TryResolve(fixture.Window, candidate,
            out category, out selected);
    }

    static void InitialOpenUsesTheSelectedChild()
    {
        Fixture fixture = new Fixture();
        CategoryIcons category;
        int selected;
        True("initial selected child resolves",
            Resolve(fixture, fixture.Children[0], out category, out selected));
        Equal("initial arcology", "Ibuls", category.Title);
        Equal("initial selected index", 0, selected);
        Equal("initial caste count", 4, category.Choices.Count);
        Equal("initial caste name", "Praetorian", category.Choices[selected].Title);
        Equal("initial typed detail", "A disciplined caste.",
            category.Choices[selected].Description);
        True("the category root never masquerades as a caste list",
            !Resolve(fixture, fixture.Root, out category, out selected));
    }

    static void MovementWithinAndAcrossArcologiesTracksNativeSelection()
    {
        Fixture fixture = new Fixture();
        CategoryIcons category;
        int selected;

        fixture.Select(0, 3);
        True("within-arcology child resolves",
            Resolve(fixture, fixture.Children[0], out category, out selected));
        Equal("within-arcology index", 3, selected);
        Equal("within-arcology name", "Consul", category.Choices[selected].Title);
        Equal("within-arcology detail",
            "+3 Ego. +15 cold resistance. Inspiring Presence. Proselytize.",
            category.Choices[selected].Description);

        fixture.Select(1, 1);
        True("the old arcology child is rejected",
            !Resolve(fixture, fixture.Children[0], out category, out selected));
        True("the newly selected arcology child resolves",
            Resolve(fixture, fixture.Children[1], out category, out selected));
        Equal("new arcology", "Ekuemekiyye", category.Title);
        Equal("new arcology count", 3, category.Choices.Count);
        Equal("new caste position", 1, selected);
        Equal("new caste name", "Priest of All Moons",
            category.Choices[selected].Title);
    }

    static void NativeRandomSelectionAndBackForwardSettleCleanly()
    {
        Fixture fixture = new Fixture();
        CategoryIcons category;
        int selected;

        // QudSubtypeModuleCategoryWindow.RandomSelection activates a child
        // row directly; parent OnEnter updates the outer selected position.
        fixture.Select(1, 2);
        True("randomly activated child resolves",
            Resolve(fixture, fixture.Children[1], out category, out selected));
        Equal("random caste", "Artifex", category.Choices[selected].Title);

        fixture.LeaveWindow();
        True("back to genotype admits no stale caste child",
            !Resolve(fixture, fixture.Children[1], out category, out selected));

        fixture.Select(0, 3);
        True("forward to castes resolves again",
            Resolve(fixture, fixture.Children[0], out category, out selected));
        Equal("forward restores native selection", "Consul",
            category.Choices[selected].Title);
    }

    static void UnsettledOrMerelySimilarChildrenAreRejected()
    {
        CategoryIcons category;
        int selected;

        Fixture copied = new Fixture();
        copied.Children[0].scrollContext.data[0] = Choice("Praetorian",
            "A disciplined caste.");
        True("same-valued copied data is not settled native data",
            !Resolve(copied, copied.Children[0], out category, out selected));

        Fixture wrongProxy = new Fixture();
        ((ScrollChildContext)wrongProxy.Root.scrollContext.contexts[0]).proxyTo =
            wrongProxy.Children[1].scrollContext;
        True("a root proxy to another child is rejected",
            !Resolve(wrongProxy, wrongProxy.Children[0], out category, out selected));

        Fixture missingClone = new Fixture();
        missingClone.Root.selectionClones.Clear();
        True("an uninstantiated selected row is rejected without creating it",
            !Resolve(missingClone, missingClone.Children[0], out category, out selected));

        Fixture invalidSelection = new Fixture();
        invalidSelection.Children[0].scrollContext.selectedPosition = 99;
        True("an invalid child selection is rejected",
            !Resolve(invalidSelection, invalidSelection.Children[0],
                out category, out selected));
    }

    static int Main()
    {
        InitialOpenUsesTheSelectedChild();
        MovementWithinAndAcrossArcologiesTracksNativeSelection();
        NativeRandomSelectionAndBackForwardSettleCleanly();
        UnsettledOrMerelySimilarChildrenAreRejected();

        if (failures == 0)
        {
            Console.WriteLine("caste list: all cases pass");
            return 0;
        }
        Console.WriteLine("caste list: " + failures + " failure(s)");
        return 1;
    }
}
