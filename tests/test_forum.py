import unittest

from newswire import forum, model

CUTOFF = "2026-06-25T08:00:00+08:00"


def post(n, title="Cannot log in to my account", **changes):
    t = f"2026-06-25T07:{n:02}:00+08:00"
    row = dict(url=f"https://topics.example/p/{n}", desk="ai", topic="support",
               family="forum", source="forum", origin="community", mode="captured",
               basis="explicit", published=t, observed=t, title=title)
    row.update(changes)
    return dict(model.normalize(row), recorded=t)


class ForumTests(unittest.TestCase):
    def test_protect_signals_before_support(self):
        for title in ("All production requests returning 503 across three regions",
                      "登录验证失败，多人反馈升级后无法登录", "Cannot log in after driver update",
                      "无法登录，官方公告要停用老入口", "Why does account verification return model_not_found?",
                      "My account locked after update to v2.4", "Cannot log in since 08:00",
                      "How do I install this new model?", "SMS verification for all users stopped working",
                      "Cannot login – still down", "权限已变化，API 计费调整",
                      "We released a local tool", "My account locked — anyone else?"):
            with self.subTest(title=title):
                self.assertEqual(forum.route(title), "signal")

    def test_tickets_and_uncertain(self):
        self.assertEqual(forum.route("How do I fix a 403 on my API key?"), "setup")
        self.assertEqual(forum.route("收不到注册验证码，能帮忙吗？"), "verification")
        self.assertEqual(forum.route("SMS OTP not received"), "verification")
        self.assertEqual(forum.route("Request to sync public API access"), "access")
        self.assertEqual(forum.route("Requesting for free credits"), "access")
        self.assertEqual(forum.route("Cannot log in"), "account")
        self.assertEqual(forum.route("Ask HN: Which speech model should I use?"), "unresolved")

    def test_order_and_count(self):
        items = [post(k) for k in (5, 2, 8, 3)]
        result, meta = forum.build(iter(items), CUTOFF)
        group, = result["groups"]
        self.assertEqual(group["examples"], [2, 3])
        self.assertEqual(group["threads"], 4)
        self.assertEqual(group["titles"], 4)
        self.assertNotIn("log in", str(result))
        self.assertEqual(result["single"], [])
        self.assertEqual(len(meta["audit"]), 4)

    def test_separation(self):
        for opts in (dict(family="independent"), dict(url="https://second.example/item"),
                     dict(title="Cannot login 403"), dict(title="Cannot login us-east-2"), dict(desk="hardware"),
                     dict(title="Cannot login after update"), dict(url=post(2)["url"]),
                     dict(origin="primary"), dict(text="Known official action.")):
            with self.subTest(options=opts):
                wire, _ = forum.build([post(1),post(2),post(3, **opts)], CUTOFF)
                self.assertEqual(wire["single"], [1, 2, 3])
                self.assertFalse(wire["groups"])

    def test_keep_locations_and_held(self):
        rows = [post(1,"SMS unavailable in Vietnam"), post(2,"SMS not received (+123)"),
                post(3,"SMS OTP"), post(4,"Cannot log in — abc@example.org")]
        wire, local = forum.build(rows, CUTOFF)
        self.assertEqual(wire["single"], [1,2,3,4])
        self.assertEqual(local["audit"][rows[3]["id"]]["route"], "review_local")
        self.assertNotIn("abc@", str(local)+str(wire))

    def test_invalid_clocks(self):
        for rows in ([post(1),post(1)], [post(2,mode="backfill")], [dict(post(3),recorded=CUTOFF)],
                     [post(5,observed="2026-06-25T06:00:00+08:00")]):
            with self.assertRaises(ValueError):
                forum.build(rows, CUTOFF)


if __name__ == "__main__":
    unittest.main()
