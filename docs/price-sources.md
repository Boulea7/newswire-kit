# 一条报价要核到哪一步

收到一个降价线索，先找出它说的商品、时间和价格类型。把真正需要核对的少数型号交给有权限的读者或本机工具，避免把一整批网页交给语言模型。

拿到供应行情或厂商合作页时，可以先用[型号菜单](supply-capture.md)按行查原件，再决定哪些商品需要核实。供应商组均价、板块更新时间都不能当作当天的零售报价。

## 先离线分组

在仓库根目录运行。每行一个可公开的规范网址，示例中的商品编号是虚构的。该命令不联网。输出只保留行号、来源组和下一步，不回显原始链接。可以加 `--counts-only` 省掉行号。

```sh
python3 -B -m newswire.price_sources <<'URLS'
https://www.chinaflashmarket.com/price/ssdchannel
https://www.chinaflashmarket.com/price/ddrchannel
https://www.jinyingpc.com/index/pathway
https://www.aistest.cn/
https://item.jd.com/123.html
URLS
```

预期 5 行。两张周表归到同一来源，估价站不进入硬件价格采样，最后一行只得到一个京东商品页线索。`verified_checkouts` 始终为 0。`platforms_without_product_link` 是连可识别的直达商品链接都没看到的平台。它不能推断覆盖率或缺货。天猫与淘宝分开列。

只按部分已知域名和路径分组，无法证明页面存在、内容正确或授权。许多分享链接、跟踪参数、短链和特殊版商品页会进入人工队列。不能用返回值控制浏览器访问。不要输入登录页、含个人标识的分享文本、私密链接或凭据。

## 分派依据

|可能的材料|下一步|不能直接推导的结论|
|---|---|---|
|[厂商商品页](brand-store.md)|校验料号及店铺，核对散片、原盒、单条和套装|有这个型号就有货|
|[公开比价](public-offers.md)、[报价卡片](display-cards.md)、[促销爆料](deal-leads.md)|找到型号、商家、更新时间、券门槛和满减条件，同一店铺在多个入口出现先合并|全网最低、人人可用、库存充足|
|[电脑报价网](wholesale.md)与[同款比较](wholesale-compare.md)|看未税批发、前后批次时间和同款变化，遇到同名日报或镜像回到原表|普通个人含税成交或昨天的价格|
|[显卡经销商](dealer-table.md)与[装机渠道](pathway.md)|分开含税列、通路单价和各类库存，两个入口共用一家报价方|两家独立渠道|
|[CFM 周表](weekly-memory.md)|按容量、速率、接口看美元周价及周内范围|国内某个型号每日现价|
|[显卡挂牌与二手](market-quotes.md)|查报价日、平均天数、当日覆盖、前一天覆盖和整批重复|单笔成交或者全平台均价|
|[VRAMGlass](https://vramglass.com/zh/index)与引用它的[硬件纪元](https://yjjy.club/gpu)|核实市场、币种、在售还是已售，转载合并|两个独立来源或实际成交|
|[示意行情](https://www.aistest.cn/)、[算力](https://gpuprice.cn/developers)、[订阅与额度](https://shukaplanet.com/api/schema/)|跳过。前者说明平台数值按比例估算，曲线含插值，后两者主营服务计费|实物整卡的采购价|

## 平台给出的数字能用到哪里

- **京东**。同一 SKU 先分自营、旗舰店和其他商家。确认地区、PLUS、以旧换新、支付优惠、运费、税和库存。只有网页可见价时记为[单页展示](retail-page.md)。
- **淘宝和天猫**。同一商品可能有多种容量、颜色、套餐和保修。商品 ID 不能替代所选 SKU。还要复查跨店满减是否要求凑单。
- **拼多多**。核对所选规格、拼单与单买、补贴资格、店铺和地区。不要拿最低规格或新客补贴替代目标款。不发起拼单。
- **抖音商城**。核对商城、直播间、短视频挂车和具体时段。商品链接、推广口令和 SKU 不是一回事。[店铺接口](https://op.jinritemai.com/docs/api-docs/14/566)需相应授权。[平台通知](https://op.jinritemai.com/docs/notice-docs/5/9650)列明 2026 年 12 月 15 日下线 `/marketing/queryFinalPrice`，不要根据旧教程接入。若使用[另一份公告](https://op.jinritemai.com/docs/notice-docs/5/8711)列明的受控接口，先确定适用范围、明细存储和获准出云范围，不能把受限明细直接转给本机模型或公开订阅。

[慢慢买历史工具](https://tool.manmanbuy.com/historylowest.aspx)可辅助回看。[慢慢买监控](https://help.manmanbuy.com/default.aspx?id=148420)和[鼎点](https://www.dingdiankj.cn/contents/44/562.html)关于覆盖范围、SKU 或接口的说法来自厂商介绍。实际选型时先抽同一批型号，要求提供时间、地区、规格、券条件、回溯方式以及是否允许对外引用。项目没有假定这些商业接口已开通。

## 交回终审

有权看到商品状态时，用[本机核价页](retail-checkout.md)复读，同一件、同店、同规格、同地区和同一优惠条件才能合并。也可以从[屏幕局部](regions.md)选出数字，再用[本机识读](vision.md)和人工复查。只保存销售条件和公开规格，登录和私人凭据留在原应用。碰到登录、验证码、限流或资格不明，按实际状态记录，继续核其他来源。

拿到的提交前应付金额应表述为特定条件下的结算预览，已经成交需要另一份成交证据。只有两次同口径实时读数时才评估变化，参见[观察记录](retail.md)。用于公开播报时删掉购买地址、账号、私有链接和原始截图。四个平台各自记已看、无法确认与缺失，不能用更多新闻稿补平电商覆盖。
