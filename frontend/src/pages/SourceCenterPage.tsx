import { useSearchParams } from "react-router-dom";

import { PageIntro, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui";
import SourceHealthPage from "@/pages/SourceHealthPage";
import SourcesPage from "@/pages/SourcesPage";

/** 视图白名单: URL 里带 ?view=health 才是体检, 其余一律落回列表 */
const HEALTH_VIEW = "health";

/**
 * 源中心: 列表与体检原本是两个并列入口 (侧栏「书源」+ 工具箱「书源体检」), 管的却是同一批
 * 书源 —— 入口重复, 用户得来回跳才知道哪个源该删. 合成一个页面两个视图后, 侧栏只留「书源」.
 *
 * 视图写进 URL (?view=health): 刷新、前进后退、分享都能落到同一屏; 旧地址 /source-health
 * 由路由重定向到这里 (见 App.tsx).
 */
export default function SourceCenterPage() {
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === HEALTH_VIEW ? HEALTH_VIEW : "list";

  const changeView = (next: string): void => {
    const search = new URLSearchParams(params);
    if (next === HEALTH_VIEW) {
      search.set("view", HEALTH_VIEW);
    } else {
      search.delete("view");
    }
    setParams(search, { replace: true });
  };

  return (
    <div className="mx-auto flex min-h-full w-full max-w-5xl flex-col px-4 pb-10 pt-5 sm:px-6 md:px-10 md:pt-8">
      <PageIntro
        eyebrow="SOURCE CENTER"
        title="书源"
        desc="管理搜索来源; 拿不准某个源还能不能用, 切到「体检」真跑一次搜索再决定去留."
      />
      <Tabs value={view} onValueChange={changeView} className="flex min-w-0 flex-col">
        <TabsList className="mb-4 self-start">
          <TabsTrigger value="list">书源列表</TabsTrigger>
          <TabsTrigger value="health">书源体检</TabsTrigger>
        </TabsList>
        {/* Radix 只在选中时挂载面板: 两个视图各自的 hook 不会同时拉书源 */}
        <TabsContent value="list" className="mt-0">
          <SourcesPage embedded />
        </TabsContent>
        <TabsContent value="health" className="mt-0">
          <SourceHealthPage embedded />
        </TabsContent>
      </Tabs>
    </div>
  );
}
